"""Общие фикстуры для тестов."""
from __future__ import annotations

import asyncio
import os
import sys
from pathlib import Path
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit
from uuid import uuid4

import pytest

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.core.api import TelegramAPI  # noqa: E402
from config import Config  # noqa: E402


class FakeAPI(TelegramAPI):
    """Подменяет сетевые вызовы Bot API, записывая всё в память."""

    def __init__(self) -> None:
        super().__init__("test-token")
        self.calls: list[tuple[str, dict]] = []
        self.messages: list[dict] = []
        self._message_id = 1000

    async def call(self, method, _files=None, _retries=3, **params):
        self.calls.append((method, params))
        if method == "getMe":
            return {"id": 42, "is_bot": True, "first_name": "Shop", "username": "test_shop_bot"}
        if method in {"sendMessage", "editMessageText"}:
            self._message_id += 1
            self.messages.append(
                {
                    "method": method,
                    "chat_id": params.get("chat_id"),
                    "text": params.get("text") or params.get("caption") or "",
                    "keyboard": params.get("reply_markup"),
                }
            )
            if method == "editMessageText":
                return True
            return {"message_id": self._message_id, "chat": {"id": params.get("chat_id")}}
        if method == "sendDocument":
            self.messages.append(
                {"method": method, "chat_id": params.get("chat_id"), "text": params.get("caption") or ""}
            )
            return {"message_id": self._message_id}
        return {"ok": True, "message_id": self._message_id}

    async def close(self) -> None:
        return None

    # --- удобные помощники для проверок ---
    def texts(self, chat_id: int | None = None) -> list[str]:
        return [
            item["text"]
            for item in self.messages
            if chat_id is None or item["chat_id"] == chat_id
        ]

    def last_text(self, chat_id: int | None = None) -> str:
        texts = self.texts(chat_id)
        return texts[-1] if texts else ""

    def last_keyboard(self, chat_id: int | None = None) -> dict | None:
        for item in reversed(self.messages):
            if chat_id is None or item["chat_id"] == chat_id:
                return item.get("keyboard")
        return None


@pytest.fixture
async def postgres_test_url():
    url = os.environ.get("TEST_POSTGRES_URL")
    if not url:
        yield ""
        return

    import asyncpg

    schema = "baltika_test_" + uuid4().hex
    admin = await asyncpg.connect(url)
    try:
        await admin.execute(f'CREATE SCHEMA "{schema}"')
        parts = urlsplit(url)
        query = dict(parse_qsl(parts.query, keep_blank_values=True))
        query["search_path"] = schema
        yield urlunsplit(parts._replace(query=urlencode(query)))
    finally:
        try:
            await admin.execute(f'DROP SCHEMA IF EXISTS "{schema}" CASCADE')
        finally:
            await admin.close()


@pytest.fixture
def config(tmp_path, postgres_test_url) -> Config:
    return Config(
        bot_token="123456:TEST-TOKEN",
        admin_ids=(1,),
        db_path=tmp_path / "shop.db",
        database_url=postgres_test_url,
        log_file=tmp_path / "bot.log",
        mock_payments=True,
        payment_poll_interval=3600,
        reservation_cleanup_interval=3600,
    )


@pytest.fixture
async def app(config):
    from app.core.app import Application

    api = FakeAPI()
    application = Application(config, api=api)
    await application.setup()
    application.api = api
    yield application
    await application.shutdown()


@pytest.fixture
def feed(app):
    """Возвращает функцию прогона обновления через приложение."""

    async def _feed(update: dict) -> None:
        await app.handle_update(update)

    return _feed


def make_message(update_id: int, user_id: int, text: str, username: str = "tester") -> dict:
    return {
        "update_id": update_id,
        "message": {
            "message_id": update_id,
            "date": 0,
            "chat": {"id": user_id, "type": "private"},
            "from": {"id": user_id, "is_bot": False, "first_name": "Тест", "username": username},
            "text": text,
        },
    }


def make_callback(update_id: int, user_id: int, data: str, message_id: int | None = None) -> dict:
    return {
        "update_id": update_id,
        "callback_query": {
            "id": f"cb{update_id}",
            "from": {"id": user_id, "is_bot": False, "first_name": "Тест", "username": "tester"},
            "data": data,
            "message": {
                "message_id": message_id or update_id,
                "date": 0,
                "chat": {"id": user_id, "type": "private"},
                "text": "…",
            },
        },
    }
