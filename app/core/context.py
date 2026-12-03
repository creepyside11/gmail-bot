"""Контекст обработчика: удобный доступ к сообщению, пользователю и API."""
from __future__ import annotations

import logging
from dataclasses import dataclass, field
from typing import Any

from app.core.api import TelegramAPI, TelegramError
from app.core.fsm import FSMContext
from app.core.keyboards import Keyboard
from app.core.types import CallbackQuery, Message, Update

log = logging.getLogger(__name__)


@dataclass
class Context:
    app: Any
    update: Update
    api: TelegramAPI
    message: Message | None
    callback: CallbackQuery | None
    user: dict | None
    fsm: FSMContext
    fsm_state: str | None = None
    bot_username: str = ""
    answered: bool = False
    _extra: dict = field(default_factory=dict)

    # ------------------------------------------------------------ свойства
    @property
    def config(self) -> Any:
        return self.app.config

    @property
    def repo(self) -> Any:
        return self.app.repo

    @property
    def settings(self) -> Any:
        return self.app.settings

    @property
    def payments(self) -> Any:
        return self.app.payments

    @property
    def chat_id(self) -> int:
        if self.callback and self.callback.message:
            return self.callback.message.chat.id
        if self.message:
            return self.message.chat.id
        return 0

    @property
    def user_id(self) -> int:
        if self.callback:
            return self.callback.from_user.id
        if self.message and self.message.from_user:
            return self.message.from_user.id
        return 0

    @property
    def tg_user(self):
        if self.callback:
            return self.callback.from_user
        if self.message:
            return self.message.from_user
        return None

    @property
    def text(self) -> str | None:
        if self.message:
            return self.message.text
        return None

    @property
    def content(self) -> str | None:
        if self.message:
            return self.message.content
        return None

    @property
    def is_command(self) -> bool:
        return bool(self.text and self.text.startswith("/"))

    @property
    def command_args(self) -> str:
        text = self.text or ""
        parts = text.split(maxsplit=1)
        return parts[1].strip() if len(parts) > 1 else ""

    @property
    def is_admin(self) -> bool:
        if not self.user:
            return False
        if self.user.get("is_admin"):
            return True
        return self.user_id in self.config.admin_ids

    @property
    def is_callback(self) -> bool:
        return self.callback is not None

    @property
    def message_id(self) -> int:
        if self.callback and self.callback.message:
            return self.callback.message.message_id
        if self.message:
            return self.message.message_id
        return 0

    # ------------------------------------------------------------ отправка
    async def reply(
        self,
        text: str,
        keyboard: Keyboard | dict | None = None,
        parse_mode: str | None = "HTML",
        **kwargs: Any,
    ) -> dict | None:
        try:
            return await self.api.send_message(
                self.chat_id, text, keyboard=keyboard, parse_mode=parse_mode, **kwargs
            )
        except TelegramError as error:
            log.warning("sendMessage в %s не удался: %s", self.chat_id, error)
            return None

    async def show(self, text: str, keyboard: Keyboard | dict | None = None) -> None:
        """Редактирует текущее сообщение, а если не вышло — отправляет новое."""
        if self.callback and self.callback.message:
            try:
                edited = await self.api.edit_message_text(
                    self.chat_id, self.callback.message.message_id, text, keyboard=keyboard
                )
                if edited:
                    return
            except TelegramError as error:
                log.debug("editMessageText не удался: %s", error)
        await self.reply(text, keyboard)

    async def edit_markup(self, keyboard: Keyboard | dict | None) -> bool:
        if self.callback and self.callback.message:
            return await self.api.edit_message_reply_markup(
                self.chat_id, self.callback.message.message_id, keyboard=keyboard
            )
        return False

    async def answer(self, text: str | None = None, alert: bool = False, url: str | None = None) -> None:
        if not self.callback:
            return
        self.answered = True
        await self.api.answer_callback_query(self.callback.id, text=text, show_alert=alert, url=url)

    async def delete(self) -> None:
        if self.message:
            await self.api.delete_message(self.chat_id, self.message.message_id)
        elif self.callback and self.callback.message:
            await self.api.delete_message(self.chat_id, self.callback.message.message_id)

    async def notify(self, text: str) -> None:
        """Отправить сообщение в тот же чат отдельным сообщением."""
        try:
            await self.api.send_message(self.chat_id, text)
        except TelegramError as error:
            log.warning("notify не удался: %s", error)
