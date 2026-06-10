"""serverless state and durable broadcast jobs

Revision ID: 0003_serverless_jobs
Revises: 0002_add_claude_skills_link
Create Date: 2026-06-10

"""
from typing import Sequence, Union

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op

revision: str = "0003_serverless_jobs"
down_revision: Union[str, None] = "0002_add_claude_skills_link"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    lang = postgresql.ENUM("RU", "KZ", "EN", name="language", create_type=False)

    op.create_table(
        "admin_sessions",
        sa.Column("admin_id", sa.BigInteger(), primary_key=True),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.func.now(),
        ),
    )

    op.create_table(
        "fsm_states",
        sa.Column("key", sa.String(length=512), primary_key=True),
        sa.Column("state", sa.String(length=255), nullable=True),
        sa.Column(
            "data",
            postgresql.JSONB(),
            nullable=False,
            server_default=sa.text("'{}'::jsonb"),
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.func.now(),
        ),
    )

    op.create_table(
        "broadcast_jobs",
        sa.Column("id", sa.BigInteger(), primary_key=True, autoincrement=True),
        sa.Column("audience", sa.String(length=16), nullable=False),
        sa.Column("text", sa.Text(), nullable=False),
        sa.Column("limit_per_language", sa.Integer(), nullable=True),
        sa.Column("admin_chat_id", sa.BigInteger(), nullable=False),
        sa.Column(
            "status", sa.String(length=32), nullable=False, server_default="pending"
        ),
        sa.Column("delivered", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("failed", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("blocked", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("skipped", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("log_filename", sa.String(length=255), nullable=True),
        sa.Column("log_csv", sa.Text(), nullable=True),
        sa.Column("error", sa.Text(), nullable=True),
        sa.Column("locked_by", sa.String(length=64), nullable=True),
        sa.Column("locked_until", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.func.now(),
        ),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("finished_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.create_index(
        "ix_broadcast_jobs_status_locked",
        "broadcast_jobs",
        ["status", "locked_until"],
        unique=False,
    )

    op.create_table(
        "broadcast_deliveries",
        sa.Column("id", sa.BigInteger(), primary_key=True, autoincrement=True),
        sa.Column(
            "job_id",
            sa.BigInteger(),
            sa.ForeignKey("broadcast_jobs.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("language", lang, nullable=False),
        sa.Column("telegram_id", sa.BigInteger(), nullable=False),
        sa.Column("username", sa.String(length=64), nullable=True),
        sa.Column(
            "status", sa.String(length=32), nullable=False, server_default="pending"
        ),
        sa.Column("attempts", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("reason", sa.String(length=64), nullable=True),
        sa.Column("error", sa.Text(), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.func.now(),
        ),
        sa.Column("processed_at", sa.DateTime(timezone=True), nullable=True),
        sa.UniqueConstraint(
            "job_id", "language", "telegram_id", name="uq_broadcast_delivery_recipient"
        ),
    )
    op.create_index(
        "ix_broadcast_deliveries_job_status",
        "broadcast_deliveries",
        ["job_id", "status"],
        unique=False,
    )


def downgrade() -> None:
    op.drop_index(
        "ix_broadcast_deliveries_job_status", table_name="broadcast_deliveries"
    )
    op.drop_table("broadcast_deliveries")
    op.drop_index("ix_broadcast_jobs_status_locked", table_name="broadcast_jobs")
    op.drop_table("broadcast_jobs")
    op.drop_table("fsm_states")
    op.drop_table("admin_sessions")
