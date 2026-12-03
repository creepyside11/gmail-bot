"""Простое in-memory FSM-хранилище с TTL."""
from __future__ import annotations

import time
from typing import Any

Key = tuple[int, int]  # (chat_id, user_id)


class FSMStorage:
    def __init__(self, ttl: int = 7200) -> None:
        self.ttl = ttl
        self._items: dict[Key, dict[str, Any]] = {}

    def _bucket(self, key: Key) -> dict[str, Any]:
        bucket = self._items.get(key)
        if bucket is None:
            bucket = {"state": None, "data": {}, "ts": time.time()}
            self._items[key] = bucket
        bucket["ts"] = time.time()
        return bucket

    def get_state(self, key: Key) -> str | None:
        bucket = self._items.get(key)
        return bucket["state"] if bucket else None

    def set_state(self, key: Key, state: str | None) -> None:
        self._bucket(key)["state"] = state

    def get_data(self, key: Key) -> dict[str, Any]:
        bucket = self._items.get(key)
        return dict(bucket["data"]) if bucket else {}

    def set_data(self, key: Key, data: dict[str, Any]) -> None:
        self._bucket(key)["data"] = dict(data)

    def update_data(self, key: Key, **kwargs: Any) -> dict[str, Any]:
        bucket = self._bucket(key)
        bucket["data"].update(kwargs)
        return dict(bucket["data"])

    def clear(self, key: Key) -> None:
        self._items.pop(key, None)

    def gc(self) -> int:
        deadline = time.time() - self.ttl
        stale = [key for key, bucket in self._items.items() if bucket["ts"] < deadline]
        for key in stale:
            self._items.pop(key, None)
        return len(stale)

    def __len__(self) -> int:
        return len(self._items)


class FSMContext:
    """Контекст состояния для конкретного чата/пользователя."""

    def __init__(self, storage: FSMStorage, chat_id: int, user_id: int) -> None:
        self.storage = storage
        self.key: Key = (chat_id, user_id)

    async def get(self) -> str | None:
        return self.storage.get_state(self.key)

    async def set(self, state: str | None) -> None:
        self.storage.set_state(self.key, state)

    async def clear(self) -> None:
        self.storage.clear(self.key)

    async def data(self) -> dict[str, Any]:
        return self.storage.get_data(self.key)

    async def get_value(self, name: str, default: Any = None) -> Any:
        return self.storage.get_data(self.key).get(name, default)

    async def update(self, **kwargs: Any) -> dict[str, Any]:
        return self.storage.update_data(self.key, **kwargs)

    async def set_data(self, data: dict[str, Any]) -> None:
        self.storage.set_data(self.key, data)

    async def pop(self, name: str, default: Any = None) -> Any:
        data = self.storage.get_data(self.key)
        value = data.pop(name, default)
        self.storage.set_data(self.key, data)
        return value
