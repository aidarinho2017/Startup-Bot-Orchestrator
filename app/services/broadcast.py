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
import logging
import uuid
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone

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
from aiogram.types import BufferedInputFile
from sqlalchemy import func, or_, select

from app.config import get_settings
from app.db.engine import session_scope
from app.db.models import BroadcastDelivery, BroadcastJob
from app.enums import Audience, Language
from app.services import users

BotFor = Callable[[Language], "Bot | None"]

logger = logging.getLogger(__name__)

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

JOB_PENDING = "pending"
JOB_RUNNING = "running"
JOB_FINISHED = "finished"
JOB_FAILED = "failed"
DELIVERY_PENDING = "pending"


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


async def enqueue_job(
    session,
    audience: Audience,
    text: str,
    *,
    admin_chat_id: int,
    limit_per_language: int | None = None,
) -> BroadcastJob:
    if limit_per_language is not None and limit_per_language < 1:
        raise ValueError("limit_per_language must be a positive integer")

    started_at = datetime.now(timezone.utc)
    job = BroadcastJob(
        audience=audience.value,
        text=text,
        limit_per_language=limit_per_language,
        admin_chat_id=admin_chat_id,
        log_filename=f"broadcast_{audience.value}_{started_at:%Y-%m-%d_%H%M%S}.csv",
    )
    session.add(job)
    await session.flush()

    for language in audience.languages():
        recipients = await users.list_active_recipients(
            session, language, limit=limit_per_language
        )
        session.add_all(
            BroadcastDelivery(
                job_id=job.id,
                language=recipient.language,
                telegram_id=recipient.telegram_id,
                username=recipient.username,
            )
            for recipient in recipients
        )

    await session.flush()
    return job


async def _claim_job(session, *, worker_id: str, lock_seconds: int) -> BroadcastJob | None:
    now = datetime.now(timezone.utc)
    result = await session.execute(
        select(BroadcastJob)
        .where(
            BroadcastJob.status.in_([JOB_PENDING, JOB_RUNNING]),
            or_(
                BroadcastJob.locked_until.is_(None),
                BroadcastJob.locked_until < now,
            ),
        )
        .order_by(BroadcastJob.created_at.asc(), BroadcastJob.id.asc())
        .with_for_update(skip_locked=True)
        .limit(1)
    )
    job = result.scalars().first()
    if job is None:
        return None

    job.status = JOB_RUNNING
    job.locked_by = worker_id
    job.locked_until = now + timedelta(seconds=lock_seconds)
    if job.started_at is None:
        job.started_at = now
    return job


async def _load_pending_deliveries(
    job_id: int, batch_size: int
) -> tuple[BroadcastJob, list[BroadcastDelivery]]:
    async with session_scope() as session:
        job = await session.get(BroadcastJob, job_id)
        if job is None:
            raise ValueError(f"Broadcast job not found: {job_id}")
        result = await session.execute(
            select(BroadcastDelivery)
            .where(
                BroadcastDelivery.job_id == job_id,
                BroadcastDelivery.status == DELIVERY_PENDING,
            )
            .order_by(BroadcastDelivery.id.asc())
            .limit(batch_size)
        )
        deliveries = list(result.scalars().all())
        return job, deliveries


async def _record_delivery_outcome(delivery_id: int, outcome: SendOutcome) -> None:
    async with session_scope() as session:
        delivery = await session.get(BroadcastDelivery, delivery_id)
        if delivery is None or delivery.status != DELIVERY_PENDING:
            return
        delivery.status = outcome.status
        delivery.attempts = outcome.attempts
        delivery.reason = outcome.reason
        delivery.error = outcome.error
        delivery.processed_at = datetime.now(timezone.utc)


async def _process_job_batch(
    job_id: int, bot_for: BotFor, *, batch_size: int
) -> int:
    job, deliveries = await _load_pending_deliveries(job_id, batch_size)
    if not deliveries:
        return 0

    settings = get_settings()
    delay = 1.0 / max(settings.broadcast_rate_per_sec, 1.0)
    text = job.text
    processed = 0

    for delivery in deliveries:
        bot = bot_for(delivery.language)
        if bot is None:
            outcome = SendOutcome("skipped", 0, "bot_not_running")
        else:
            recipient = users.BroadcastRecipient(
                telegram_id=delivery.telegram_id,
                username=delivery.username,
                language=delivery.language,
            )
            outcome = await _safe_send(bot, recipient, text)

        await _record_delivery_outcome(delivery.id, outcome)
        processed += 1
        await asyncio.sleep(delay)

    return processed


def _delivery_timestamp(delivery: BroadcastDelivery) -> str:
    value = delivery.processed_at or delivery.created_at or datetime.now(timezone.utc)
    if value.tzinfo is None:
        value = value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc).isoformat(timespec="seconds").replace(
        "+00:00", "Z"
    )


async def _build_report_from_job(session, job: BroadcastJob) -> BroadcastReport:
    result = await session.execute(
        select(BroadcastDelivery)
        .where(BroadcastDelivery.job_id == job.id)
        .order_by(BroadcastDelivery.id.asc())
    )
    deliveries = list(result.scalars().all())
    log_rows = [
        BroadcastLogEntry(
            timestamp=_delivery_timestamp(delivery),
            audience=Audience(job.audience),
            language=delivery.language,
            telegram_id=delivery.telegram_id,
            username=delivery.username,
            final_status=delivery.status,
            attempts=delivery.attempts,
            reason=delivery.reason or "",
            error=delivery.error or "",
        )
        for delivery in deliveries
    ]

    skipped_languages = sorted(
        {delivery.language for delivery in deliveries if delivery.status == "skipped"},
        key=lambda language: language.value,
    )
    return BroadcastReport(
        delivered=job.delivered,
        failed=job.failed,
        blocked=job.blocked,
        skipped=job.skipped,
        skipped_languages=skipped_languages,
        limit_per_language=job.limit_per_language,
        log_filename=job.log_filename or f"broadcast_{job.id}.csv",
        log_csv=_build_log_csv(log_rows),
    )


async def _refresh_job_status(session, job_id: int) -> BroadcastReport | None:
    job = await session.get(BroadcastJob, job_id)
    if job is None:
        raise ValueError(f"Broadcast job not found: {job_id}")

    result = await session.execute(
        select(BroadcastDelivery.status, func.count())
        .where(BroadcastDelivery.job_id == job_id)
        .group_by(BroadcastDelivery.status)
    )
    counts = {status: int(count) for status, count in result.all()}
    job.delivered = counts.get("delivered", 0)
    job.failed = counts.get("failed", 0)
    job.blocked = counts.get("blocked", 0)
    job.skipped = counts.get("skipped", 0)

    if counts.get(DELIVERY_PENDING, 0) > 0:
        job.status = JOB_RUNNING
        job.locked_by = None
        job.locked_until = None
        return None

    job.status = JOB_FINISHED
    job.finished_at = datetime.now(timezone.utc)
    job.locked_by = None
    job.locked_until = None
    report = await _build_report_from_job(session, job)
    job.log_csv = report.log_csv.decode("utf-8-sig")
    return report


def format_report(report: BroadcastReport, audience: Audience) -> str:
    lines = [
        f"✅ Рассылка завершена (аудитория: {audience.value})",
        "",
    ]
    if report.limit_per_language:
        lines.append(f"Лимит: {report.limit_per_language} на язык")
    lines.extend(
        [
            f"Доставлено: {report.delivered}",
            f"Не доставлено: {report.failed}",
            f"Заблокировали бота: {report.blocked}",
        ]
    )
    if report.skipped:
        skipped_langs = ", ".join(l.value for l in report.skipped_languages)
        lines.append(f"Пропущено (бот не запущен — {skipped_langs}): {report.skipped}")
    return "\n".join(lines)


async def send_report_log(bot: Bot, admin_chat: int, report: BroadcastReport) -> None:
    if not report.log_csv:
        return
    document = BufferedInputFile(
        report.log_csv, filename=report.log_filename or "broadcast_log.csv"
    )
    await bot.send_document(
        chat_id=admin_chat, document=document, caption="CSV лог рассылки"
    )


async def _notify_job_finished(
    admin_bot: Bot, job_id: int, report: BroadcastReport
) -> None:
    async with session_scope() as session:
        job = await session.get(BroadcastJob, job_id)
        if job is None:
            return
        audience = Audience(job.audience)
        admin_chat_id = job.admin_chat_id

    try:
        await admin_bot.send_message(admin_chat_id, format_report(report, audience))
        await send_report_log(admin_bot, admin_chat_id, report)
    except Exception:
        logger.exception("Failed to notify admin about completed broadcast job %s", job_id)


async def _mark_job_failed(job_id: int, exc: BaseException) -> None:
    async with session_scope() as session:
        job = await session.get(BroadcastJob, job_id)
        if job is None:
            return
        job.status = JOB_FAILED
        job.error = _short_error(exc)
        job.locked_by = None
        job.locked_until = None
        job.finished_at = datetime.now(timezone.utc)


async def process_queued_jobs(
    bot_for: BotFor,
    admin_bot: Bot,
    *,
    batch_size: int | None = None,
    max_jobs: int = 1,
) -> list[dict[str, int | str | bool]]:
    settings = get_settings()
    worker_id = uuid.uuid4().hex[:16]
    effective_batch_size = batch_size or settings.broadcast_batch_size
    results: list[dict[str, int | str | bool]] = []

    for _ in range(max_jobs):
        async with session_scope() as session:
            job = await _claim_job(
                session,
                worker_id=worker_id,
                lock_seconds=settings.broadcast_job_lock_seconds,
            )
            if job is None:
                break
            job_id = job.id

        try:
            processed = await _process_job_batch(
                job_id, bot_for, batch_size=effective_batch_size
            )
            async with session_scope() as session:
                report = await _refresh_job_status(session, job_id)

            finished = report is not None
            if report is not None:
                await _notify_job_finished(admin_bot, job_id, report)
            results.append(
                {
                    "job_id": job_id,
                    "processed": processed,
                    "finished": finished,
                }
            )
        except Exception as exc:
            await _mark_job_failed(job_id, exc)
            results.append(
                {
                    "job_id": job_id,
                    "processed": 0,
                    "finished": False,
                    "error": _short_error(exc),
                }
            )

    return results
