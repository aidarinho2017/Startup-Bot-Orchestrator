"""Database-backed aiogram FSM storage for serverless deployments."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from aiogram.fsm.state import State
from aiogram.fsm.storage.base import (
    BaseStorage,
    DefaultKeyBuilder,
    StateType,
    StorageKey,
)
from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert as pg_insert

from app.db.engine import session_scope
from app.db.models import FsmState


class DatabaseStorage(BaseStorage):
    def __init__(self) -> None:
        self.key_builder = DefaultKeyBuilder(
            prefix="admin_fsm", with_bot_id=True, with_destiny=True
        )

    def _key(self, key: StorageKey) -> str:
        return self.key_builder.build(key)

    async def set_state(self, key: StorageKey, state: StateType = None) -> None:
        value = state.state if isinstance(state, State) else state
        storage_key = self._key(key)
        async with session_scope() as session:
            stmt = pg_insert(FsmState).values(key=storage_key, state=value, data={})
            await session.execute(
                stmt.on_conflict_do_update(
                    index_elements=["key"],
                    set_={"state": value},
                )
            )

    async def get_state(self, key: StorageKey) -> str | None:
        async with session_scope() as session:
            result = await session.execute(
                select(FsmState.state).where(FsmState.key == self._key(key))
            )
            return result.scalar_one_or_none()

    async def set_data(self, key: StorageKey, data: Mapping[str, Any]) -> None:
        storage_key = self._key(key)
        payload = dict(data)
        async with session_scope() as session:
            stmt = pg_insert(FsmState).values(
                key=storage_key, state=None, data=payload
            )
            await session.execute(
                stmt.on_conflict_do_update(
                    index_elements=["key"],
                    set_={"data": payload},
                )
            )

    async def get_data(self, key: StorageKey) -> dict[str, Any]:
        async with session_scope() as session:
            result = await session.execute(
                select(FsmState.data).where(FsmState.key == self._key(key))
            )
            data = result.scalar_one_or_none()
            return dict(data or {})

    async def close(self) -> None:
        return None
