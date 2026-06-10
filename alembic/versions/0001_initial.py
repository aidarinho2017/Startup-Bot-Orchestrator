"""initial schema: users, content, links

Revision ID: 0001_initial
Revises:
Create Date: 2026-06-07

"""
from typing import Sequence, Union

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op

revision: str = "0001_initial"
down_revision: Union[str, None] = None
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    bind = op.get_bind()

    language = postgresql.ENUM("RU", "KZ", "EN", name="language")
    user_status = postgresql.ENUM("active", "blocked", name="user_status")
    language.create(bind, checkfirst=True)
    user_status.create(bind, checkfirst=True)

    # Reference the already-created types (do not re-create per column).
    lang = postgresql.ENUM("RU", "KZ", "EN", name="language", create_type=False)
    status = postgresql.ENUM("active", "blocked", name="user_status", create_type=False)

    op.create_table(
        "users",
        sa.Column("id", sa.BigInteger(), primary_key=True, autoincrement=True),
        sa.Column("telegram_id", sa.BigInteger(), nullable=False),
        sa.Column("username", sa.String(length=64), nullable=True),
        sa.Column("first_name", sa.String(length=255), nullable=True),
        sa.Column("language", lang, nullable=False),
        sa.Column("status", status, nullable=False, server_default="active"),
        sa.Column(
            "first_seen",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.func.now(),
        ),
        sa.Column(
            "last_activity",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.func.now(),
        ),
        sa.UniqueConstraint(
            "telegram_id", "language", name="uq_users_telegram_language"
        ),
    )
    op.create_index(
        "ix_users_language_status", "users", ["language", "status"], unique=False
    )

    op.create_table(
        "content",
        sa.Column("language", lang, primary_key=True),
        sa.Column("welcome_text", sa.Text(), nullable=False),
        sa.Column("template_text", sa.Text(), nullable=False),
        sa.Column("link_block_text", sa.Text(), nullable=False),
        sa.Column("gpt_system_prompt", sa.Text(), nullable=False),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=True,
        ),
    )

    op.create_table(
        "links",
        sa.Column("language", lang, primary_key=True),
        sa.Column("gpt_link", sa.String(length=512), nullable=True),
        sa.Column("gemini_link", sa.String(length=512), nullable=True),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=True,
        ),
    )


def downgrade() -> None:
    op.drop_table("links")
    op.drop_table("content")
    op.drop_index("ix_users_language_status", table_name="users")
    op.drop_table("users")
    postgresql.ENUM(name="user_status").drop(op.get_bind(), checkfirst=True)
    postgresql.ENUM(name="language").drop(op.get_bind(), checkfirst=True)
