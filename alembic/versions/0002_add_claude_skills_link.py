"""add claude skills link

Revision ID: 0002_add_claude_skills_link
Revises: 0001_initial
Create Date: 2026-06-09

"""
from typing import Sequence, Union

import sqlalchemy as sa

from alembic import op

revision: str = "0002_add_claude_skills_link"
down_revision: Union[str, None] = "0001_initial"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

CHATGPT_URL = "https://chatgpt.com/g/g-6a265fe78ff08191a401481f3b343b13-kbtu-ai-startup-incubator"
CLAUDE_SKILLS_URL = "https://github.com/startup-course-com/Best-Claude-Skills-by-AI-Startup-Course.com"


def upgrade() -> None:
    op.add_column(
        "links",
        sa.Column("claude_skills_link", sa.String(length=512), nullable=True),
    )
    op.execute(
        sa.text(
            """
            UPDATE links
            SET
                gpt_link = COALESCE(gpt_link, :chatgpt_url),
                claude_skills_link = COALESCE(
                    claude_skills_link, :claude_skills_url
                )
            """
        ).bindparams(
            chatgpt_url=CHATGPT_URL,
            claude_skills_url=CLAUDE_SKILLS_URL,
        )
    )


def downgrade() -> None:
    op.drop_column("links", "claude_skills_link")
