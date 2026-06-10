"""OpenAI short-reply generation with a hard timeout and safe fallback.

``generate_body`` returns just the assistant's text (the caller appends the link
block). It returns ``None`` on any failure or empty output so the caller can
fall back to the template — the user always gets a reply.
"""

from __future__ import annotations

import logging

from openai import APIError, APITimeoutError, AsyncOpenAI, RateLimitError

from app.config import get_settings

logger = logging.getLogger(__name__)

_client: AsyncOpenAI | None = None


def get_client() -> AsyncOpenAI | None:
    global _client
    settings = get_settings()
    if not settings.openai_api_key:
        return None
    if _client is None:
        _client = AsyncOpenAI(api_key=settings.openai_api_key)
    return _client


async def generate_body(system_prompt: str, user_text: str) -> str | None:
    settings = get_settings()
    client = get_client()
    if client is None:
        logger.warning("OPENAI_API_KEY not set; falling back to template reply.")
        return None
    try:
        response = await client.with_options(
            timeout=settings.openai_timeout
        ).chat.completions.create(
            model=settings.openai_model,
            messages=[
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": user_text},
            ],
            max_completion_tokens=settings.openai_max_tokens,
        )
        text = (response.choices[0].message.content or "").strip()
        return text or None
    except (APITimeoutError, RateLimitError, APIError) as exc:
        logger.warning("OpenAI call failed (%s); falling back to template.", exc)
        return None
    except Exception:  # pragma: no cover - defensive: never crash the handler
        logger.exception("Unexpected OpenAI error; falling back to template.")
        return None
