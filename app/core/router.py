"""Роутер обработчиков с приоритетом состояний FSM."""
from __future__ import annotations

import logging
from dataclasses import dataclass, field
from typing import Awaitable, Callable, Sequence

log = logging.getLogger(__name__)

HandlerFunc = Callable[[object], Awaitable[None]]


@dataclass(slots=True)
class HandlerSpec:
    func: HandlerFunc
    kind: str  # message | callback
    filters: Sequence[Callable] = field(default_factory=tuple)
    state: str | None = None
    order: int = 0

    def state_matches(self, current: str | None) -> bool:
        if self.state is None:
            return True
        if self.state.endswith("*"):
            return (current or "").startswith(self.state[:-1])
        return current == self.state


class Router:
    def __init__(self, name: str = "root") -> None:
        self.name = name
        self._handlers: list[HandlerSpec] = []
        self._counter = 0

    # ------------------------------------------------------------- регистрация
    def _add(self, kind: str, func: HandlerFunc, filters: Sequence[Callable], state: str | None) -> None:
        self._counter += 1
        self._handlers.append(
            HandlerSpec(func=func, kind=kind, filters=tuple(filters), state=state, order=self._counter)
        )

    def message(self, *filters: Callable, state: str | None = None):
        def decorator(func: HandlerFunc) -> HandlerFunc:
            self._add("message", func, filters, state)
            return func

        return decorator

    def callback(self, *filters: Callable, state: str | None = None):
        def decorator(func: HandlerFunc) -> HandlerFunc:
            self._add("callback", func, filters, state)
            return func

        return decorator

    def include(self, other: "Router", *extra_filters: Callable) -> "Router":
        """Подключает роутер, опционально добавляя общие фильтры (например, «только админ»)."""
        for spec in other._handlers:
            self._counter += 1
            self._handlers.append(
                HandlerSpec(
                    func=spec.func,
                    kind=spec.kind,
                    filters=tuple(extra_filters) + spec.filters,
                    state=spec.state,
                    order=self._counter,
                )
            )
        return self

    # ------------------------------------------------------------- поиск
    def match(self, ctx) -> HandlerFunc | None:
        kind = "callback" if ctx.callback else "message"
        is_command = ctx.is_command
        # сначала обработчики, привязанные к состоянию, затем общие (в порядке регистрации)
        ordered = sorted(
            (spec for spec in self._handlers if spec.kind == kind),
            key=lambda spec: (spec.state is None, spec.order),
        )
        for spec in ordered:
            if spec.state is not None:
                if is_command:
                    continue
                if not spec.state_matches(ctx.fsm_state):
                    continue
            try:
                if all(flt(ctx) for flt in spec.filters):
                    return spec.func
            except Exception:  # фильтр не должен ронять обработку
                log.exception("Ошибка в фильтре %s", flt_name(spec))
        return None

    @property
    def handlers_count(self) -> int:
        return len(self._handlers)


def flt_name(spec: HandlerSpec) -> str:
    return getattr(spec.func, "__qualname__", str(spec.func))
