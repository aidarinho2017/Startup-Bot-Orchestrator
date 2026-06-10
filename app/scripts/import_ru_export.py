"""Import a legacy Russian Telegram bot JSON export into the users table.

Dry-run by default::

    python -m app.scripts.import_ru_export vladimirpopov-92cd1-export.json

Apply to the configured database::

    python -m app.scripts.import_ru_export vladimirpopov-92cd1-export.json --apply
"""

from __future__ import annotations

import argparse
import asyncio
import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from sqlalchemy import func
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import User
from app.enums import Language

SERVICE_CHAT_IDS = {777000}


@dataclass(frozen=True)
class ImportedUser:
    telegram_id: int
    username: str | None
    first_name: str | None


@dataclass(frozen=True)
class ParseReport:
    users: list[ImportedUser]
    total_chats: int
    skipped_service: int = 0
    skipped_non_numeric: int = 0
    skipped_empty: int = 0
    reminder_count: int = 0


def _clean_text(value: Any, max_len: int) -> str | None:
    if value is None:
        return None
    text = str(value).strip()
    if not text:
        return None
    return text[:max_len]


def _extract_username(record: dict[str, Any]) -> str | None:
    return _clean_text(
        record.get("Telegram_Username") or record.get("Telegram Username"), 64
    )


def _extract_first_name(record: dict[str, Any]) -> str | None:
    return _clean_text(record.get("fname") or record.get("Telegram Firstname"), 255)


def parse_export(path: Path) -> ParseReport:
    with path.open(encoding="utf-8") as file:
        data = json.load(file)

    chats = data.get("chats", {})
    if not isinstance(chats, dict):
        raise ValueError("Expected top-level 'chats' object in export JSON.")

    users: list[ImportedUser] = []
    skipped_service = 0
    skipped_non_numeric = 0
    skipped_empty = 0

    for raw_chat_id, raw_record in chats.items():
        try:
            telegram_id = int(raw_chat_id)
        except (TypeError, ValueError):
            skipped_non_numeric += 1
            continue

        if telegram_id in SERVICE_CHAT_IDS:
            skipped_service += 1
            continue

        if isinstance(raw_record, dict):
            username = _extract_username(raw_record)
            first_name = _extract_first_name(raw_record)
        elif isinstance(raw_record, str):
            username = None
            first_name = _clean_text(raw_record, 255)
        else:
            username = None
            first_name = None

        if username is None and first_name is None:
            skipped_empty += 1
            continue

        users.append(
            ImportedUser(
                telegram_id=telegram_id,
                username=username,
                first_name=first_name,
            )
        )

    reminder = data.get("reminder", {})
    reminder_count = len(reminder) if isinstance(reminder, dict) else 0
    return ParseReport(
        users=users,
        total_chats=len(chats),
        skipped_service=skipped_service,
        skipped_non_numeric=skipped_non_numeric,
        skipped_empty=skipped_empty,
        reminder_count=reminder_count,
    )


async def import_users(session: AsyncSession, parsed_users: list[ImportedUser]) -> int:
    if not parsed_users:
        return 0

    rows = [
        {
            "telegram_id": user.telegram_id,
            "language": Language.RU,
            "username": user.username,
            "first_name": user.first_name,
        }
        for user in parsed_users
    ]

    stmt = pg_insert(User).values(rows)
    stmt = stmt.on_conflict_do_update(
        constraint="uq_users_telegram_language",
        set_={
            "username": func.coalesce(stmt.excluded.username, User.username),
            "first_name": func.coalesce(stmt.excluded.first_name, User.first_name),
            "last_activity": func.now(),
        },
    )
    result = await session.execute(stmt)
    return int(result.rowcount or 0)


def _print_report(report: ParseReport) -> None:
    print(f"Total chats in export: {report.total_chats}")
    print(f"Importable RU users: {len(report.users)}")
    print(f"Reminder records ignored: {report.reminder_count}")
    print(f"Skipped service chats: {report.skipped_service}")
    print(f"Skipped non-numeric chat IDs: {report.skipped_non_numeric}")
    print(f"Skipped empty records: {report.skipped_empty}")
    print()
    print("Sample normalized users:")
    for user in report.users[:10]:
        print(
            f"- {user.telegram_id}: username={user.username or '-'}, "
            f"first_name={user.first_name or '-'}"
        )


async def _apply(report: ParseReport) -> int:
    from app.db.engine import dispose_engine, session_scope

    try:
        async with session_scope() as session:
            return await import_users(session, report.users)
    finally:
        await dispose_engine()


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Import legacy Russian Telegram bot users into the RU audience."
    )
    parser.add_argument("export_path", type=Path, help="Path to the JSON export file.")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument(
        "--apply",
        action="store_true",
        help="Write users to the configured database. Default is dry-run.",
    )
    mode.add_argument(
        "--dry-run",
        action="store_true",
        help="Inspect and print what would be imported without writing.",
    )
    return parser


def main() -> int:
    args = build_parser().parse_args()
    report = parse_export(args.export_path)
    _print_report(report)

    if not args.apply:
        print()
        print("Dry-run only. Re-run with --apply to import these users.")
        return 0

    imported = asyncio.run(_apply(report))
    print()
    print(f"Database import complete. Rows inserted/updated: {imported}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
