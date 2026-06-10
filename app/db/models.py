"""ORM models: users + editable content/links per language.

The ``language`` Postgres ENUM is defined once and reused across tables so it is
created exactly once. ``Content`` and ``Link`` hold all admin-editable text so
changes take effect without code edits.
"""

from __future__ import annotations

from datetime import datetime

from sqlalchemy import (
    BigInteger,
    DateTime,
    Enum as SAEnum,
    Index,
    String,
    Text,
    UniqueConstraint,
    func,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base
from app.enums import Language, UserStatus

# Store enum *values* ("RU"/"KZ"/"EN", "active"/"blocked"), not member names.
language_enum = SAEnum(
    Language, name="language", values_callable=lambda e: [m.value for m in e]
)
user_status_enum = SAEnum(
    UserStatus, name="user_status", values_callable=lambda e: [m.value for m in e]
)


class User(Base):
    __tablename__ = "users"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    telegram_id: Mapped[int] = mapped_column(BigInteger, nullable=False)
    username: Mapped[str | None] = mapped_column(String(64))
    first_name: Mapped[str | None] = mapped_column(String(255))
    language: Mapped[Language] = mapped_column(language_enum, nullable=False)
    status: Mapped[UserStatus] = mapped_column(
        user_status_enum, nullable=False, server_default=UserStatus.ACTIVE.value
    )
    first_seen: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    last_activity: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )

    __table_args__ = (
        # A person can use several language bots -> one row per (telegram_id, language).
        UniqueConstraint("telegram_id", "language", name="uq_users_telegram_language"),
        Index("ix_users_language_status", "language", "status"),
    )


class Content(Base):
    __tablename__ = "content"

    language: Mapped[Language] = mapped_column(language_enum, primary_key=True)
    welcome_text: Mapped[str] = mapped_column(Text, nullable=False)
    template_text: Mapped[str] = mapped_column(Text, nullable=False)
    link_block_text: Mapped[str] = mapped_column(Text, nullable=False)
    gpt_system_prompt: Mapped[str] = mapped_column(Text, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now()
    )


class Link(Base):
    __tablename__ = "links"

    language: Mapped[Language] = mapped_column(language_enum, primary_key=True)
    gpt_link: Mapped[str | None] = mapped_column(String(512))
    gemini_link: Mapped[str | None] = mapped_column(String(512))
    claude_skills_link: Mapped[str | None] = mapped_column(String(512))
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now()
    )
