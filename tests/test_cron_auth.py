import unittest
from types import SimpleNamespace

from app.routers.webhooks import _cron_authorized


def _request(app_env="prod", cron_secret=None):
    settings = SimpleNamespace(app_env=app_env, cron_secret=cron_secret)
    registry = SimpleNamespace(settings=settings)
    state = SimpleNamespace(registry=registry)
    app = SimpleNamespace(state=state)
    return SimpleNamespace(app=app)


class CronAuthTests(unittest.TestCase):
    def test_prod_requires_secret(self):
        self.assertFalse(_cron_authorized(_request(), None, None))

    def test_prod_accepts_bearer_secret(self):
        request = _request(cron_secret="secret")

        self.assertTrue(_cron_authorized(request, "Bearer secret", None))

    def test_prod_accepts_header_secret(self):
        request = _request(cron_secret="secret")

        self.assertTrue(_cron_authorized(request, None, "secret"))

    def test_dev_allows_missing_secret(self):
        self.assertTrue(_cron_authorized(_request(app_env="dev"), None, None))
