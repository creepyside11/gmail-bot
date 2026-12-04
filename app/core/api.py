"""Асинхронный клиент Telegram Bot API на aiohttp (без aiogram/pydantic)."""
from __future__ import annotations

import asyncio
import io
import logging
from typing import Any, Iterable

import aiohttp

log = logging.getLogger(__name__)

DEFAULT_BASE_URL = "https://api.telegram.org"


class TelegramError(Exception):
    """Ошибка вызова метода Bot API."""

    def __init__(self, method: str, code: int, description: str, retry_after: int | None = None):
        self.method = method
        self.code = code
        self.description = description
        self.retry_after = retry_after
        super().__init__(f"{method}: [{code}] {description}")


def _markup(keyboard: Any) -> dict | None:
    if keyboard is None:
        return None
    if hasattr(keyboard, "markup"):
        return keyboard.markup()
    return keyboard


class TelegramAPI:
    def __init__(
        self,
        token: str,
        base_url: str = DEFAULT_BASE_URL,
        timeout: float = 45.0,
    ) -> None:
        self.token = token
        self.base_url = base_url.rstrip("/")
        self._url = f"{self.base_url}/bot{token}"
        self._timeout = timeout
        self._session: aiohttp.ClientSession | None = None
        self._session_lock = asyncio.Lock()

    # ------------------------------------------------------------------ служебное
    async def session(self) -> aiohttp.ClientSession:
        async with self._session_lock:
            if self._session is None or self._session.closed:
                self._session = aiohttp.ClientSession(
                    timeout=aiohttp.ClientTimeout(total=self._timeout, connect=min(self._timeout, 10)),
                    headers={"User-Agent": "gmail-shop-bot/1.0"},
                )
            return self._session

    async def close(self) -> None:
        if self._session and not self._session.closed:
            await self._session.close()
        self._session = None

    async def call(self, method: str, _files: dict | None = None, _retries: int = 3, **params: Any) -> Any:
        """Вызов метода Bot API. Повторяет запрос при 429 и сетевых сбоях."""
        payload = {key: value for key, value in params.items() if value is not None}
        session = await self.session()

        for attempt in range(_retries + 1):
            try:
                if _files:
                    form = aiohttp.FormData()
                    for key, value in payload.items():
                        if isinstance(value, (dict, list)):
                            import json

                            form.add_field(key, json.dumps(value), content_type="application/json")
                        else:
                            form.add_field(key, str(value))
                    for field_name, (filename, content) in _files.items():
                        form.add_field(
                            field_name,
                            content,
                            filename=filename,
                            content_type="application/octet-stream",
                        )
                    request = session.post(self._url + "/" + method, data=form)
                else:
                    request = session.post(self._url + "/" + method, json=payload)

                async with request as response:
                    try:
                        data = await response.json(content_type=None)
                    except Exception:
                        data = {"ok": False, "error_code": response.status, "description": "invalid response"}
            except (aiohttp.ClientError, asyncio.TimeoutError) as error:
                if attempt >= _retries:
                    raise TelegramError(method, 0, f"сетевая ошибка: {type(error).__name__}") from None
                await asyncio.sleep(1.5 * (attempt + 1))
                continue

            if data.get("ok"):
                return data.get("result")

            code = int(data.get("error_code") or 0)
            description = str(data.get("description") or "")
            retry_after = (data.get("parameters") or {}).get("retry_after")

            if code == 429:
                delay = int(retry_after or 3)
                log.warning("Telegram 429 на %s, ждём %s c", method, delay)
                if attempt >= _retries:
                    raise TelegramError(method, code, description, delay)
                await asyncio.sleep(delay + 0.5)
                continue

            if code >= 500 and attempt < _retries:
                await asyncio.sleep(1.0 * (attempt + 1))
                continue

            raise TelegramError(method, code, description, retry_after)

        raise TelegramError(method, 0, "неизвестная ошибка")

    # ------------------------------------------------------------------ хелперы
    async def get_me(self) -> dict:
        return await self.call("getMe")

    async def send_message(
        self,
        chat_id: int,
        text: str,
        keyboard: Any = None,
        parse_mode: str | None = "HTML",
        disable_preview: bool = True,
        reply_to_message_id: int | None = None,
    ) -> dict:
        return await self.call(
            "sendMessage",
            chat_id=chat_id,
            text=text,
            parse_mode=parse_mode,
            link_preview_options={"is_disabled": True} if disable_preview else None,
            reply_markup=_markup(keyboard),
            reply_to_message_id=reply_to_message_id,
        )

    async def edit_message_text(
        self,
        chat_id: int,
        message_id: int,
        text: str,
        keyboard: Any = None,
        parse_mode: str | None = "HTML",
    ) -> bool:
        try:
            await self.call(
                "editMessageText",
                chat_id=chat_id,
                message_id=message_id,
                text=text,
                parse_mode=parse_mode,
                link_preview_options={"is_disabled": True},
                reply_markup=_markup(keyboard) or {"inline_keyboard": []},
            )
            return True
        except TelegramError as error:
            if "message is not modified" in error.description:
                return True
            if "message can't be edited" in error.description or "message to edit not found" in error.description:
                return False
            raise

    async def edit_message_reply_markup(self, chat_id: int, message_id: int, keyboard: Any = None) -> bool:
        try:
            await self.call(
                "editMessageReplyMarkup",
                chat_id=chat_id,
                message_id=message_id,
                reply_markup=_markup(keyboard) or {"inline_keyboard": []},
            )
            return True
        except TelegramError as error:
            if "message is not modified" in error.description:
                return True
            return False

    async def answer_callback_query(
        self,
        callback_query_id: str,
        text: str | None = None,
        show_alert: bool = False,
        url: str | None = None,
        cache_time: int = 0,
    ) -> bool:
        try:
            await self.call(
                "answerCallbackQuery",
                callback_query_id=callback_query_id,
                text=text,
                show_alert=show_alert,
                url=url,
                cache_time=cache_time,
            )
            return True
        except TelegramError as error:
            log.debug("answerCallbackQuery: %s", error)
            return False

    async def delete_message(self, chat_id: int, message_id: int) -> bool:
        try:
            await self.call("deleteMessage", chat_id=chat_id, message_id=message_id)
            return True
        except TelegramError:
            return False

    async def send_document(
        self,
        chat_id: int,
        filename: str,
        content: bytes,
        caption: str | None = None,
        keyboard: Any = None,
    ) -> dict:
        return await self.call(
            "sendDocument",
            _files={"document": (filename, io.BytesIO(content))},
            chat_id=chat_id,
            caption=caption,
            parse_mode="HTML",
            reply_markup=_markup(keyboard),
        )

    async def send_photo(
        self,
        chat_id: int,
        photo: str,
        caption: str | None = None,
        keyboard: Any = None,
    ) -> dict:
        return await self.call(
            "sendPhoto",
            chat_id=chat_id,
            photo=photo,
            caption=caption,
            parse_mode="HTML",
            reply_markup=_markup(keyboard),
        )

    async def copy_message(
        self, chat_id: int, from_chat_id: int, message_id: int, keyboard: Any = None
    ) -> dict:
        return await self.call(
            "copyMessage",
            chat_id=chat_id,
            from_chat_id=from_chat_id,
            message_id=message_id,
            reply_markup=_markup(keyboard),
        )

    async def get_updates(
        self,
        offset: int = 0,
        timeout: int = 30,
        allowed_updates: Iterable[str] | None = None,
    ) -> list[dict]:
        return await self.call(
            "getUpdates",
            _retries=1,
            offset=offset,
            timeout=timeout,
            allowed_updates=list(allowed_updates) if allowed_updates else None,
        )

    async def set_webhook(self, url: str, secret_token: str, allowed_updates: Iterable[str]) -> bool:
        await self.call(
            "setWebhook",
            url=url,
            secret_token=secret_token,
            allowed_updates=list(allowed_updates),
            drop_pending_updates=False,
        )
        return True

    async def delete_webhook(self, drop_pending_updates: bool = False) -> bool:
        await self.call("deleteWebhook", drop_pending_updates=drop_pending_updates)
        return True

    async def set_my_commands(self, commands: list[dict], scope: dict | None = None) -> bool:
        await self.call("setMyCommands", commands=commands, scope=scope)
        return True

    async def send_chat_action(self, chat_id: int, action: str = "typing") -> bool:
        try:
            await self.call("sendChatAction", chat_id=chat_id, action=action)
            return True
        except TelegramError:
            return False
