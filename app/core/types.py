"""Лёгкие обёртки над объектами Telegram Bot API (без внешних зависимостей)."""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Optional

from app.utils import h


@dataclass(slots=True)
class User:
    id: int
    is_bot: bool = False
    first_name: str = ""
    last_name: str | None = None
    username: str | None = None
    language_code: str | None = None

    @classmethod
    def from_dict(cls, data: dict | None) -> Optional["User"]:
        if not data:
            return None
        return cls(
            id=int(data.get("id", 0)),
            is_bot=bool(data.get("is_bot", False)),
            first_name=data.get("first_name") or "",
            last_name=data.get("last_name"),
            username=data.get("username"),
            language_code=data.get("language_code"),
        )

    @property
    def full_name(self) -> str:
        return " ".join(part for part in (self.first_name, self.last_name) if part).strip()

    @property
    def mention(self) -> str:
        name = h(self.full_name or "пользователь")
        return f'<a href="tg://user?id={self.id}">{name}</a>'


@dataclass(slots=True)
class Chat:
    id: int
    type: str = "private"
    username: str | None = None
    title: str | None = None

    @classmethod
    def from_dict(cls, data: dict | None) -> Optional["Chat"]:
        if not data:
            return None
        return cls(
            id=int(data.get("id", 0)),
            type=data.get("type", "private"),
            username=data.get("username"),
            title=data.get("title"),
        )


@dataclass(slots=True)
class Message:
    message_id: int
    chat: Chat
    from_user: User | None = None
    text: str | None = None
    caption: str | None = None
    date: int = 0
    raw: dict = field(default_factory=dict)

    @classmethod
    def from_dict(cls, data: dict | None) -> Optional["Message"]:
        if not data:
            return None
        chat = Chat.from_dict(data.get("chat"))
        if chat is None:
            return None
        return cls(
            message_id=int(data.get("message_id", 0)),
            chat=chat,
            from_user=User.from_dict(data.get("from")),
            text=data.get("text"),
            caption=data.get("caption"),
            date=int(data.get("date", 0)),
            raw=data,
        )

    @property
    def content(self) -> str | None:
        return self.text if self.text is not None else self.caption


@dataclass(slots=True)
class CallbackQuery:
    id: str
    from_user: User
    data: str | None = None
    message: Message | None = None
    inline_message_id: str | None = None
    raw: dict = field(default_factory=dict)

    @classmethod
    def from_dict(cls, data: dict | None) -> Optional["CallbackQuery"]:
        if not data:
            return None
        user = User.from_dict(data.get("from"))
        if user is None:
            return None
        return cls(
            id=str(data.get("id", "")),
            from_user=user,
            data=data.get("data"),
            message=Message.from_dict(data.get("message")),
            inline_message_id=data.get("inline_message_id"),
            raw=data,
        )


@dataclass(slots=True)
class Update:
    update_id: int
    message: Message | None = None
    callback_query: CallbackQuery | None = None
    raw: dict = field(default_factory=dict)

    @classmethod
    def from_dict(cls, data: dict) -> "Update":
        return cls(
            update_id=int(data.get("update_id", 0)),
            message=Message.from_dict(data.get("message") or data.get("edited_message")),
            callback_query=CallbackQuery.from_dict(data.get("callback_query")),
            raw=data,
        )
