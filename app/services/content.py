"""Editable per-language content + links, with a small in-process TTL cache.

Every outbound message is assembled as: body + the shared link block
(``link_block_text`` followed by the GPT/Gemini/Claude resource URLs). Admin edits invalidate
the cache so changes appear within one message, without a restart.

Messages are sent as plain text (no HTML parse mode), so Telegram auto-links
the URLs and we never have to escape AI output or user-edited text.
"""

from __future__ import annotations

import time
from dataclasses import dataclass

from sqlalchemy import update
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import Content, Link
from app.enums import Language

CACHE_TTL_SECONDS = 60.0

CONTENT_FIELDS = {"welcome_text", "template_text", "link_block_text", "gpt_system_prompt"}
LINK_FIELDS = {"gpt_link", "gemini_link", "claude_skills_link"}


@dataclass(frozen=True)
class ContentBundle:
    welcome_text: str
    template_text: str
    link_block_text: str
    gpt_system_prompt: str
    gpt_link: str | None
    gemini_link: str | None
    claude_skills_link: str | None


_cache: dict[Language, tuple[float, ContentBundle]] = {}


def invalidate(language: Language) -> None:
    _cache.pop(language, None)


async def get_bundle(session: AsyncSession, language: Language) -> ContentBundle:
    now = time.monotonic()
    cached = _cache.get(language)
    if cached and cached[0] > now:
        return cached[1]

    content = await session.get(Content, language)
    link = await session.get(Link, language)
    bundle = ContentBundle(
        welcome_text=content.welcome_text if content else "",
        template_text=content.template_text if content else "",
        link_block_text=content.link_block_text if content else "",
        gpt_system_prompt=content.gpt_system_prompt if content else "",
        gpt_link=link.gpt_link if link else None,
        gemini_link=link.gemini_link if link else None,
        claude_skills_link=link.claude_skills_link if link else None,
    )
    _cache[language] = (now + CACHE_TTL_SECONDS, bundle)
    return bundle


def render_links(
    gpt_link: str | None,
    gemini_link: str | None,
    claude_skills_link: str | None,
) -> str:
    lines: list[str] = []
    if gpt_link:
        lines.append(f"ChatGPT Startup Assistant: {gpt_link}")
    if gemini_link:
        lines.append(f"Gemini Assistant: {gemini_link}")
    if claude_skills_link:
        lines.append(f"Claude Skills for Startup Founders: {claude_skills_link}")
    return "\n".join(lines)


def assemble_message(body: str, bundle: ContentBundle) -> str:
    """Combine a message body with the shared link block."""
    parts = [body.strip()]
    if bundle.link_block_text.strip():
        parts.append(bundle.link_block_text.strip())
    links = render_links(
        bundle.gpt_link, bundle.gemini_link, bundle.claude_skills_link
    )
    if links:
        parts.append(links)
    return "\n\n".join(part for part in parts if part)


# ---- Admin editing helpers ----

async def update_content_field(
    session: AsyncSession, language: Language, field: str, value: str
) -> None:
    if field not in CONTENT_FIELDS:
        raise ValueError(f"Unknown content field: {field}")
    await session.execute(
        update(Content).where(Content.language == language).values({field: value})
    )
    invalidate(language)


async def update_link_field(
    session: AsyncSession, language: Language, field: str, value: str
) -> None:
    if field not in LINK_FIELDS:
        raise ValueError(f"Unknown link field: {field}")
    await session.execute(
        update(Link).where(Link.language == language).values({field: value})
    )
    invalidate(language)
