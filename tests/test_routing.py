"""Проверка, что все кнопки и команды находят обработчик."""
from __future__ import annotations

import pytest

from app.core.context import Context
from app.core.fsm import FSMContext
from app.core.types import CallbackQuery, Chat, Message, Update, User
from tests.conftest import make_callback, make_message

USER_CALLBACKS = [
    "m:main",
    "m:shop",
    "m:shop:1",
    "m:orders",
    "m:orders:2",
    "m:profile",
    "m:topup",
    "m:promo",
    "m:support",
    "m:faq",
    "noop",
    "p:open:1",
    "q:1:2",
    "buy:1",
    "pay:1:crypto",
    "pay:1:balance",
    "ord:view:1",
    "ord:check:1",
    "ord:cancel:1",
    "ord:creds:1",
    "ord:mock:1",
    "tp:amt:30000",
    "tp:custom",
    "tp:go:30000:crypto",
    "promo:enter",
    "promo:clear",
    "sup:write",
]

ADMIN_CALLBACKS = [
    "ad:panel",
    "ad:stats",
    "ad:logs",
    "ad:export",
    "ad:export:orders",
    "ad:export:stock",
    "ad:export:users",
    "ad:admins",
    "ad:admins:add",
    "ad:admins:123:del",
    "ad:prod",
    "ad:prod:add",
    "ad:prod:1",
    "ad:prod:1:toggle",
    "ad:prod:1:del",
    "ad:prod:1:del:yes",
    "ad:prod:1:edit:price",
    "ad:prod:1:edit:title",
    "ad:prod:1:edit:description",
    "ad:prod:1:edit:warranty",
    "ad:prod:1:edit:emoji",
    "ad:stock",
    "ad:stock:1",
    "ad:stock:1:add",
    "ad:stock:1:list",
    "ad:stock:1:export",
    "ad:stock:1:clear",
    "ad:stock:1:clear:yes",
    "ad:stock:1:del:5",
    "ad:orders",
    "ad:orders:pending:0",
    "ad:orders:paid:1",
    "ad:orders:all:0",
    "ad:orders:find",
    "ad:order:1",
    "ad:order:1:check",
    "ad:order:1:resend",
    "ad:order:1:cancel",
    "ad:order:1:refund",
    "ad:order:1:deliver",
    "ad:users",
    "ad:users:1",
    "ad:users:find",
    "ad:user:555",
    "ad:user:555:ban",
    "ad:user:555:balance",
    "ad:user:555:msg",
    "ad:user:555:admin",
    "ad:promos",
    "ad:promo:add",
    "ad:promo:kind:percent",
    "ad:promo:kind:fixed",
    "ad:promo:1:toggle",
    "ad:promo:1:del",
    "ad:settings",
    "ad:set:shop_name",
    "ad:set:payments_crypto",
    "ad:broadcast",
    "ad:bc:send",
    "ad:bc:cancel",
    "ad:payments",
    "ad:payments:check",
    "ad:payments:1",
]


def build_context(app, user_id: int, *, data: str | None = None, text: str | None = None) -> Context:
    user = {"tg_id": user_id, "is_admin": 1 if user_id in app.config.admin_ids else 0, "balance_kop": 0}
    if data is not None:
        raw = make_callback(1, user_id, data)
        update = Update.from_dict(raw)
        message = None
        callback = update.callback_query
    else:
        raw = make_message(1, user_id, text or "/start")
        update = Update.from_dict(raw)
        message = update.message
        callback = None
    return Context(
        app=app,
        update=update,
        api=app.api,
        message=message,
        callback=callback,
        user=user,
        fsm=FSMContext(app.fsm, user_id, user_id),
        fsm_state=app.fsm.get_state((user_id, user_id)),
        bot_username=app.bot_username,
    )


@pytest.mark.parametrize("data", USER_CALLBACKS)
async def test_user_callbacks_are_routed(app, data):
    ctx = build_context(app, 100, data=data)
    assert app.router.match(ctx) is not None, f"нет обработчика для {data}"


@pytest.mark.parametrize("data", ADMIN_CALLBACKS)
async def test_admin_callbacks_are_routed(app, data):
    ctx = build_context(app, 1, data=data)
    handler = app.router.match(ctx)
    assert handler is not None, f"нет обработчика для {data}"
    assert handler.__module__.startswith("app.handlers.admin"), f"{data} обработан не админкой"


async def test_commands_are_routed(app):
    for command in ("/start", "/shop", "/orders", "/profile", "/help"):
        ctx = build_context(app, 100, text=command)
        assert app.router.match(ctx) is not None, command
    ctx = build_context(app, 1, text="/admin")
    assert app.router.match(ctx).__module__.endswith("panel")


async def test_unknown_callback_falls_back(app):
    ctx = build_context(app, 100, data="unknown:thing")
    assert app.router.match(ctx) is None


async def test_admin_state_handlers(app):
    states = {
        "admin:prod:add": "Название товара",
        "admin:prod:edit": "1290",
        "admin:stock:add": "a@b.c:pass",
        "admin:promo:add": "SALE10",
        "admin:user:balance": "500",
        "admin:user:msg": "Привет",
        "admin:users:find": "555",
        "admin:orders:find": "1",
        "admin:broadcast": "Текст рассылки",
        "admin:admins:add": "555",
        "admin:set": "Мой магазин",
        "user:topup_amount": "500",
        "user:promo": "SALE10",
        "user:support": "Не пришли данные",
    }
    for state, text in states.items():
        app.fsm.set_state((1, 1), state)
        ctx = build_context(app, 1, text=text)
        assert app.router.match(ctx) is not None, f"нет обработчика для состояния {state}"
    app.fsm.clear((1, 1))
