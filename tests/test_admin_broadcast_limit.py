import unittest

from app.bots import admin_handlers
from app.enums import Audience
from app.services import broadcast


class BroadcastLimitParsingTests(unittest.TestCase):
    def test_accepts_positive_integer_limits(self):
        self.assertEqual(admin_handlers._parse_broadcast_limit("50"), 50)
        self.assertEqual(admin_handlers._parse_broadcast_limit(" 99 "), 99)
        self.assertEqual(admin_handlers._parse_broadcast_limit("100"), 100)

    def test_rejects_invalid_limits(self):
        for value in ("", "0", "-1", "ten", "1.5", None):
            with self.subTest(value=value):
                self.assertIsNone(admin_handlers._parse_broadcast_limit(value))

    def test_report_shows_limit(self):
        report = broadcast.BroadcastReport(delivered=5, limit_per_language=50)

        text = admin_handlers._format_report(report, Audience.RU)

        self.assertIn("Лимит: 50 на язык", text)
        self.assertIn("Доставлено: 5", text)
