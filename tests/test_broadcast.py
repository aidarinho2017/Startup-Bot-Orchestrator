import csv
import io
import unittest
from contextlib import asynccontextmanager
from types import SimpleNamespace

from aiogram.exceptions import (
    TelegramForbiddenError,
    TelegramNetworkError,
    TelegramRetryAfter,
)

from app.enums import Audience, Language
from app.services import broadcast, users


class FakeBot:
    def __init__(self, outcomes):
        self.outcomes = list(outcomes)
        self.calls = 0

    async def send_message(self, telegram_id, text):
        self.calls += 1
        outcome = self.outcomes.pop(0)
        if isinstance(outcome, BaseException):
            raise outcome
        return outcome


class RecordingBot:
    def __init__(self):
        self.messages = []

    async def send_message(self, telegram_id, text):
        self.messages.append((telegram_id, text))
        return object()


class BroadcastSendTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.recipient = users.BroadcastRecipient(
            telegram_id=123, username="user123", language=Language.RU
        )
        self.sleeps = []
        self.original_sleep = broadcast.asyncio.sleep

        async def fake_sleep(delay):
            self.sleeps.append(delay)

        broadcast.asyncio.sleep = fake_sleep

    async def asyncTearDown(self):
        broadcast.asyncio.sleep = self.original_sleep

    async def test_network_error_retries_then_succeeds(self):
        bot = FakeBot([TelegramNetworkError(object(), "network"), object()])

        outcome = await broadcast._safe_send(bot, self.recipient, "hello")

        self.assertEqual(outcome.status, "delivered")
        self.assertEqual(outcome.attempts, 2)
        self.assertEqual(bot.calls, 2)
        self.assertEqual(self.sleeps, [2.0])

    async def test_retry_after_waits_then_succeeds(self):
        retry = TelegramRetryAfter(object(), "too many requests", retry_after=7)
        bot = FakeBot([retry, object()])

        outcome = await broadcast._safe_send(bot, self.recipient, "hello")

        self.assertEqual(outcome.status, "delivered")
        self.assertEqual(outcome.attempts, 2)
        self.assertEqual(bot.calls, 2)
        self.assertEqual(self.sleeps, [7])

    async def test_network_error_fails_after_three_attempts(self):
        bot = FakeBot(
            [
                TelegramNetworkError(object(), "network 1"),
                TelegramNetworkError(object(), "network 2"),
                TelegramNetworkError(object(), "network 3"),
            ]
        )

        outcome = await broadcast._safe_send(bot, self.recipient, "hello")

        self.assertEqual(outcome.status, "failed")
        self.assertEqual(outcome.attempts, 3)
        self.assertEqual(outcome.reason, "network_error")
        self.assertEqual(bot.calls, 3)
        self.assertEqual(self.sleeps, [2.0, 5.0])

    async def test_forbidden_marks_blocked_without_retry(self):
        marked = []
        original_mark_blocked = broadcast._mark_blocked

        async def fake_mark_blocked(telegram_id, language):
            marked.append((telegram_id, language))

        broadcast._mark_blocked = fake_mark_blocked
        try:
            forbidden = TelegramForbiddenError(object(), "bot was blocked")
            bot = FakeBot([forbidden])

            outcome = await broadcast._safe_send(bot, self.recipient, "hello")

            self.assertEqual(outcome.status, "blocked")
            self.assertEqual(outcome.attempts, 1)
            self.assertEqual(outcome.reason, "bot_blocked")
            self.assertEqual(bot.calls, 1)
            self.assertEqual(marked, [(123, Language.RU)])
            self.assertEqual(self.sleeps, [])
        finally:
            broadcast._mark_blocked = original_mark_blocked


class BroadcastCsvTests(unittest.TestCase):
    def test_csv_contains_delivery_log_row(self):
        row = broadcast.BroadcastLogEntry(
            timestamp="2026-06-09T10:00:00Z",
            audience=Audience.RU,
            language=Language.RU,
            telegram_id=123,
            username="user123",
            final_status="failed",
            attempts=3,
            reason="network_error",
            error="timeout",
        )

        csv_bytes = broadcast._build_log_csv([row])
        decoded = csv_bytes.decode("utf-8-sig")
        rows = list(csv.DictReader(io.StringIO(decoded)))

        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["audience"], "RU")
        self.assertEqual(rows[0]["language"], "RU")
        self.assertEqual(rows[0]["telegram_id"], "123")
        self.assertEqual(rows[0]["username"], "user123")
        self.assertEqual(rows[0]["final_status"], "failed")
        self.assertEqual(rows[0]["attempts"], "3")
        self.assertEqual(rows[0]["reason"], "network_error")


class BroadcastRunLimitTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.original_get_settings = broadcast.get_settings
        self.original_session_scope = broadcast.session_scope
        self.original_list_active_recipients = broadcast.users.list_active_recipients
        self.original_sleep = broadcast.asyncio.sleep

        @asynccontextmanager
        async def fake_session_scope():
            yield object()

        async def fake_sleep(delay):
            return None

        broadcast.get_settings = lambda: SimpleNamespace(broadcast_rate_per_sec=1000)
        broadcast.session_scope = fake_session_scope
        broadcast.asyncio.sleep = fake_sleep

    async def asyncTearDown(self):
        broadcast.get_settings = self.original_get_settings
        broadcast.session_scope = self.original_session_scope
        broadcast.users.list_active_recipients = self.original_list_active_recipients
        broadcast.asyncio.sleep = self.original_sleep

    def _recipients(self, language, count):
        return [
            users.BroadcastRecipient(
                telegram_id=int(f"{index}{len(language.value)}"),
                username=f"{language.value.lower()}{index}",
                language=language,
            )
            for index in range(1, count + 1)
        ]

    async def test_all_limit_applies_per_language(self):
        pools = {
            Language.RU: self._recipients(Language.RU, 3),
            Language.KZ: self._recipients(Language.KZ, 3),
            Language.EN: self._recipients(Language.EN, 3),
        }
        calls = []

        async def fake_list_active_recipients(session, language, *, limit=None):
            calls.append((language, limit))
            return pools[language][:limit]

        bots = {language: RecordingBot() for language in Language}
        broadcast.users.list_active_recipients = fake_list_active_recipients

        report = await broadcast.run(
            bots.get, Audience.ALL, "hello", limit_per_language=2
        )

        self.assertEqual(report.delivered, 6)
        self.assertEqual(report.limit_per_language, 2)
        self.assertEqual(calls, [(Language.RU, 2), (Language.KZ, 2), (Language.EN, 2)])
        self.assertTrue(all(len(bot.messages) == 2 for bot in bots.values()))

    async def test_skipped_language_logs_only_limited_recipients(self):
        pool = self._recipients(Language.RU, 3)

        async def fake_list_active_recipients(session, language, *, limit=None):
            return pool[:limit]

        broadcast.users.list_active_recipients = fake_list_active_recipients

        report = await broadcast.run(
            lambda language: None, Audience.RU, "hello", limit_per_language=2
        )

        decoded = report.log_csv.decode("utf-8-sig")
        rows = list(csv.DictReader(io.StringIO(decoded)))
        self.assertEqual(report.skipped, 2)
        self.assertEqual(report.skipped_languages, [Language.RU])
        self.assertEqual(len(rows), 2)
        self.assertTrue(all(row["final_status"] == "skipped" for row in rows))
