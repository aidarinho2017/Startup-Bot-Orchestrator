"""Register or delete Telegram webhooks outside the app lifespan.

Production deploys should run this after WEBHOOK_BASE_URL and stable webhook
secrets are configured. Keeping it outside FastAPI startup avoids serverless
shutdowns deleting Telegram webhooks.
"""

from __future__ import annotations

import argparse
import asyncio

from app.bots.registry import BotRegistry
from app.config import get_settings
from app.db.engine import dispose_engine, get_sessionmaker


async def _run(action: str) -> None:
    registry = BotRegistry(get_settings(), get_sessionmaker())
    try:
        if action == "set":
            await registry.set_webhooks()
            print("Webhooks registered.")
        else:
            await registry.delete_webhooks()
            print("Webhooks deleted.")
    finally:
        await registry.close()
        await dispose_engine()


def main() -> int:
    parser = argparse.ArgumentParser(description="Manage Telegram bot webhooks.")
    parser.add_argument("action", choices=["set", "delete"])
    args = parser.parse_args()
    asyncio.run(_run(args.action))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
