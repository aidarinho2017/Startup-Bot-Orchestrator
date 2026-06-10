"""Throttled, language-routed broadcast sender.

Each recipient is messaged via *their own language bot* (a KZ user gets the KZ
bot). Languages whose bot is not running are reported as skipped rather than
sent. Sends are paced under Telegram's ~30 msg/s global cap; blocked users are
marked, transient failures are retried and counted.

``run`` takes a ``bot_for`` callable instead of importing the registry, to keep
this module free of the bot/handler import cycle.
"""

from __future__ import annotations

import asyncio
import csv
import io
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime, timezone

from aiogram import Bot
from aiogram.exceptions import (
    TelegramAPIError,
    TelegramBadRequest,
    TelegramForbiddenError,
    TelegramNetworkError,
    TelegramNotFound,
    TelegramRetryAfter,
    TelegramServerError,
)

from app.config import get_settings
from app.db.engine import session_scope
from app.enums import Audience, Language
from app.services import users

BotFor = Callable[[Language], "Bot | None"]

MAX_SEND_ATTEMPTS = 3
RETRY_BACKOFF_SECONDS = (2.0, 5.0)
MAX_ERROR_LENGTH = 300
CSV_FIELDS = [
    "timestamp",
    "audience",
    "language",
    "telegram_id",
    "username",
    "final_status",
    "attempts",
    "reason",
    "error",
]


@dataclass
class BroadcastReport:
    delivered: int = 0
    failed: int = 0
    blocked: int = 0
    skipped: int = 0
    skipped_languages: list[Language] = field(default_factory=list)
    limit_per_language: int | None = None
    log_filename: str = ""
    log_csv: bytes = field(default=b"", repr=False)


@dataclass(frozen=True)
class SendOutcome:
    status: str
    attempts: int
    reason: str
    error: str = ""


@dataclass(frozen=True)
class BroadcastLogEntry:
    timestamp: str
    audience: Audience
    language: Language
    telegram_id: int
    username: str | None
    final_status: str
    attempts: int
    reason: str
    error: str = ""

    def as_row(self) -> dict[str, str | int]:
        return {
            "timestamp": self.timestamp,
            "audience": self.audience.value,
            "language": self.language.value,
            "telegram_id": self.telegram_id,
            "username": self.username or "",
            "final_status": self.final_status,
            "attempts": self.attempts,
            "reason": self.reason,
            "error": self.error,
        }


def _timestamp() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds").replace(
        "+00:00", "Z"
    )


def _short_error(exc: BaseException) -> str:
    text = " ".join(str(exc).split())
    if len(text) <= MAX_ERROR_LENGTH:
        return text
    return text[: MAX_ERROR_LENGTH - 3] + "..."


def _retry_backoff(attempt: int) -> float:
    return RETRY_BACKOFF_SECONDS[min(attempt - 1, len(RETRY_BACKOFF_SECONDS) - 1)]


def _api_error_reason(exc: TelegramAPIError) -> str:
    if isinstance(exc, TelegramBadRequest):
        return "bad_request"
    if isinstance(exc, TelegramNotFound):
        return "not_found"
    return "api_error"


def _build_log_csv(rows: list[BroadcastLogEntry]) -> bytes:
    buffer = io.StringIO(newline="")
    writer = csv.DictWriter(buffer, fieldnames=CSV_FIELDS)
    writer.writeheader()
    for row in rows:
        writer.writerow(row.as_row())
    return buffer.getvalue().encode("utf-8-sig")


def _log_entry(
    audience: Audience, recipient: users.BroadcastRecipient, outcome: SendOutcome
) -> BroadcastLogEntry:
    return BroadcastLogEntry(
        timestamp=_timestamp(),
        audience=audience,
        language=recipient.language,
        telegram_id=recipient.telegram_id,
        username=recipient.username,
        final_status=outcome.status,
        attempts=outcome.attempts,
        reason=outcome.reason,
        error=outcome.error,
    )


async def _mark_blocked(telegram_id: int, language: Language) -> None:
    async with session_scope() as session:
        await users.mark_blocked(session, telegram_id=telegram_id, language=language)


async def _safe_send(
    bot: Bot, recipient: users.BroadcastRecipient, text: str
) -> SendOutcome:
    for attempt in range(1, MAX_SEND_ATTEMPTS + 1):
        try:
            await bot.send_message(recipient.telegram_id, text)
            return SendOutcome("delivered", attempt, "ok")
        except TelegramForbiddenError as exc:
            await _mark_blocked(recipient.telegram_id, recipient.language)
            return SendOutcome("blocked", attempt, "bot_blocked", _short_error(exc))
        except TelegramRetryAfter as exc:
            if attempt < MAX_SEND_ATTEMPTS:
                await asyncio.sleep(exc.retry_after)
                continue
            return SendOutcome("failed", attempt, "retry_after", _short_error(exc))
        except (TelegramNetworkError, TelegramServerError) as exc:
            if attempt < MAX_SEND_ATTEMPTS:
                await asyncio.sleep(_retry_backoff(attempt))
                continue
            reason = (
                "server_error"
                if isinstance(exc, TelegramServerError)
                else "network_error"
            )
            return SendOutcome("failed", attempt, reason, _short_error(exc))
        except TelegramAPIError as exc:
            return SendOutcome(
                "failed", attempt, _api_error_reason(exc), _short_error(exc)
            )
        except Exception as exc:
            if attempt < MAX_SEND_ATTEMPTS:
                await asyncio.sleep(_retry_backoff(attempt))
                continue
            return SendOutcome(
                "failed", attempt, "unexpected_error", _short_error(exc)
            )

    return SendOutcome("failed", MAX_SEND_ATTEMPTS, "unexpected_error")


async def run(
    bot_for: BotFor,
    audience: Audience,
    text: str,
    *,
    limit_per_language: int | None = None,
) -> BroadcastReport:
    if limit_per_language is not None and limit_per_language < 1:
        raise ValueError("limit_per_language must be a positive integer")

    settings = get_settings()
    delay = 1.0 / max(settings.broadcast_rate_per_sec, 1.0)
    started_at = datetime.now(timezone.utc)
    report = BroadcastReport(
        limit_per_language=limit_per_language,
        log_filename=f"broadcast_{audience.value}_{started_at:%Y-%m-%d_%H%M%S}.csv",
    )
    log_rows: list[BroadcastLogEntry] = []

    for language in audience.languages():
        async with session_scope() as session:
            recipients = await users.list_active_recipients(
                session, language, limit=limit_per_language
            )

        bot = bot_for(language)
        if bot is None:
            report.skipped += len(recipients)
            if recipients:
                report.skipped_languages.append(language)
            for recipient in recipients:
                outcome = SendOutcome("skipped", 0, "bot_not_running")
                log_rows.append(_log_entry(audience, recipient, outcome))
            continue

        for recipient in recipients:
            outcome = await _safe_send(bot, recipient, text)
            setattr(report, outcome.status, getattr(report, outcome.status) + 1)
            log_rows.append(_log_entry(audience, recipient, outcome))
            await asyncio.sleep(delay)

    report.log_csv = _build_log_csv(log_rows)
    return report
