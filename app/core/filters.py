"""Фильтры обработчиков: команды, тексты, callback-данные, состояние FSM."""
from __future__ import annotations

import re
from typing import Any, Pattern


class BaseFilter:
    def __call__(self, ctx: Any) -> bool:  # pragma: no cover - интерфейс
        raise NotImplementedError


class Command(BaseFilter):
    """Совпадение с /command или /command@bot [аргументы]."""

    def __init__(self, *names: str) -> None:
        self.names = {name.lower().lstrip("/") for name in names}

    def __call__(self, ctx: Any) -> bool:
        if not ctx.message or not ctx.text:
            return False
        if not ctx.text.startswith("/"):
            return False
        head = ctx.text.split(maxsplit=1)[0][1:]
        head = head.split("@", 1)[0]
        return head.lower() in self.names


class Text(BaseFilter):
    """Точное совпадение текста (без учёта регистра)."""

    def __init__(self, *variants: str) -> None:
        self.variants = {v.strip().lower() for v in variants}

    def __call__(self, ctx: Any) -> bool:
        return bool(ctx.text) and ctx.text.strip().lower() in self.variants


class TextStartswith(BaseFilter):
    def __init__(self, *prefixes: str, ignore_case: bool = True) -> None:
        self.prefixes = prefixes
        self.ignore_case = ignore_case

    def __call__(self, ctx: Any) -> bool:
        text = ctx.text or ""
        if self.ignore_case:
            text = text.lower()
            return any(text.startswith(p.lower()) for p in self.prefixes)
        return any(text.startswith(p) for p in self.prefixes)


class Callback(BaseFilter):
    """Префикс callback_data: Callback('m:') поймает 'm:main'."""

    def __init__(self, *prefixes: str) -> None:
        self.prefixes = prefixes

    def __call__(self, ctx: Any) -> bool:
        if not ctx.callback or ctx.callback.data is None:
            return False
        return any(ctx.callback.data.startswith(p) for p in self.prefixes)


class CallbackExact(BaseFilter):
    def __init__(self, *values: str) -> None:
        self.values = set(values)

    def __call__(self, ctx: Any) -> bool:
        return bool(ctx.callback) and ctx.callback.data in self.values


class Regex(BaseFilter):
    def __init__(self, pattern: str | Pattern[str], flags: int = re.IGNORECASE) -> None:
        self.pattern = re.compile(pattern, flags) if isinstance(pattern, str) else pattern

    def __call__(self, ctx: Any) -> bool:
        return bool(ctx.text) and bool(self.pattern.search(ctx.text))


class AnyContent(BaseFilter):
    """Любое сообщение с текстом или подписью (не команда)."""

    def __call__(self, ctx: Any) -> bool:
        return bool(ctx.message) and not ctx.is_command


class AnyUpdate(BaseFilter):
    def __call__(self, ctx: Any) -> bool:
        return True
