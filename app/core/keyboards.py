"""Построитель inline-клавиатур."""
from __future__ import annotations

from typing import Any, Iterable


class Button:
    __slots__ = ("text", "data", "url", "web_app", "pay")

    def __init__(
        self,
        text: str,
        data: str | None = None,
        url: str | None = None,
        web_app: str | None = None,
        pay: bool = False,
    ) -> None:
        self.text = text
        self.data = data
        self.url = url
        self.web_app = web_app
        self.pay = pay

    def to_dict(self) -> dict[str, Any]:
        payload: dict[str, Any] = {"text": self.text}
        if self.url:
            payload["url"] = self.url
        elif self.web_app:
            payload["web_app"] = {"url": self.web_app}
        elif self.pay:
            payload["pay"] = True
        else:
            payload["callback_data"] = (self.data or "")[:64]
        return payload


def btn(
    text: str,
    data: str | None = None,
    url: str | None = None,
    web_app: str | None = None,
    pay: bool = False,
) -> Button:
    return Button(text, data=data, url=url, web_app=web_app, pay=pay)


class Keyboard:
    """Простая сборка сетки кнопок.

        k = Keyboard()
        k.row(btn("Купить", "buy:1"), btn("Назад", "back"))
        k.markup()  ->  {'inline_keyboard': [[...]]}
    """

    __slots__ = ("_rows",)

    def __init__(self, rows: Iterable[Iterable[Button]] | None = None) -> None:
        self._rows: list[list[Button]] = [list(row) for row in rows] if rows else []

    def row(self, *buttons: Button | str) -> "Keyboard":
        prepared: list[Button] = []
        for item in buttons:
            if isinstance(item, Button):
                prepared.append(item)
            else:  # текст без callback — просто заглушка-разделитель не нужна
                prepared.append(Button(str(item), data="noop"))
        if prepared:
            self._rows.append(prepared)
        return self

    def add(self, *buttons: Button) -> "Keyboard":
        for button in buttons:
            self._rows.append([button])
        return self

    def grid(self, buttons: Iterable[Button], columns: int = 2) -> "Keyboard":
        row: list[Button] = []
        for button in buttons:
            row.append(button)
            if len(row) == columns:
                self._rows.append(row)
                row = []
        if row:
            self._rows.append(row)
        return self

    def extend(self, other: "Keyboard") -> "Keyboard":
        self._rows.extend(other._rows)
        return self

    def copy(self) -> "Keyboard":
        return Keyboard([list(row) for row in self._rows])

    def __len__(self) -> int:
        return sum(len(row) for row in self._rows)

    def __bool__(self) -> bool:
        return bool(self._rows)

    def markup(self) -> dict[str, Any] | None:
        if not self._rows:
            return None
        return {
            "inline_keyboard": [
                [button.to_dict() for button in row] for row in self._rows if row
            ]
        }


def back_row(data: str = "m:main", text: str = "⬅️ Назад") -> Button:
    return btn(text, data)
