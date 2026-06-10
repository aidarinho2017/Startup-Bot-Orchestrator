import unittest

from app.db.engine import _database_url_for_engine


class DatabaseUrlTests(unittest.TestCase):
    def test_prod_postgresql_url_uses_asyncpg_and_disables_cache(self):
        url = _database_url_for_engine(
            "postgresql://user:pass@example.com:5432/postgres", prod=True
        )

        self.assertEqual(url.drivername, "postgresql+asyncpg")
        self.assertEqual(url.query["prepared_statement_cache_size"], "0")

    def test_dev_keeps_existing_asyncpg_url_query(self):
        url = _database_url_for_engine(
            "postgresql+asyncpg://user:pass@example.com/db?ssl=require", prod=False
        )

        self.assertEqual(url.drivername, "postgresql+asyncpg")
        self.assertEqual(url.query["ssl"], "require")
        self.assertNotIn("prepared_statement_cache_size", url.query)
