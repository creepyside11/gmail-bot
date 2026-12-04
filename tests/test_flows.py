"""Сквозные сценарии через обработчики бота."""
from __future__ import annotations

from tests.conftest import make_callback, make_message


def keyboard_buttons(keyboard: dict | None) -> list[dict]:
    if not keyboard:
        return []
    return [button for row in keyboard.get("inline_keyboard", []) for button in row]


async def test_start_and_main_menu(app, feed):
    await feed(make_message(1, 100, "/start"))
    text = app.api.last_text(100)
    assert "Baltika Market" in text
    assert "баланс" in text.lower()
    buttons = keyboard_buttons(app.api.last_keyboard(100))
    assert any(button.get("callback_data") == "m:shop" for button in buttons)


async def test_purchase_flow_with_demo_payment(app, feed):
    await app.repo.add_stock(1, ["acc1@gmail.com:p1", "acc2@gmail.com:p2", "acc3@gmail.com:p3"])

    await feed(make_message(1, 100, "/start"))
    await feed(make_callback(2, 100, "m:shop"))
    assert "Каталог" in app.api.last_text(100)

    await feed(make_callback(3, 100, "p:open:1"))
    assert "Цена" in app.api.last_text(100)

    await feed(make_callback(4, 100, "q:1:2"))
    await feed(make_callback(5, 100, "buy:1"))
    assert "Выберите способ оплаты" in app.api.last_text(100)

    await feed(make_callback(6, 100, "pay:1:crypto"))
    orders = await app.repo.list_orders()
    order = orders[0]
    assert order["status"] == "pending"
    assert order["total_kop"] == 9800
    assert order["qty"] == 2
    assert (await app.repo.stock_breakdown(1))["reserved"] == 2
    assert "Заказ #" in app.api.last_text(100)

    await feed(make_callback(7, 100, f"ord:mock:{order['id']}"))
    fresh = await app.repo.get_order(order["id"])
    assert fresh["status"] == "delivered"
    assert "acc1@gmail.com:p1" in fresh["credentials"]
    assert "acc2@gmail.com:p2" in fresh["credentials"]
    assert "acc1@gmail.com:p1" in app.api.last_text(100)
    assert (await app.repo.stock_breakdown(1))["sold"] == 2

    # повторная выдача данных
    await feed(make_callback(8, 100, f"ord:creds:{order['id']}"))
    assert "acc1@gmail.com:p1" in app.api.last_text(100)


async def test_topup_flow(app, feed):
    await feed(make_message(1, 100, "/start"))
    await feed(make_callback(2, 100, "m:topup"))
    await feed(make_callback(3, 100, "tp:amt:30000"))
    await feed(make_callback(4, 100, "tp:go:30000:crypto"))

    order = (await app.repo.list_orders())[0]
    assert order["kind"] == "topup"
    assert order["total_kop"] == 30000

    await feed(make_callback(5, 100, f"ord:mock:{order['id']}"))
    user = await app.repo.get_user(100)
    assert user["balance_kop"] == 30000
    assert any("Баланс пополнен" in text for text in app.api.texts(100))


async def test_balance_purchase(app, feed):
    await app.repo.ensure_user(101, "buyer", "Покупатель")
    await app.repo.adjust_balance(101, 50000)
    await app.repo.add_stock(1, ["bal@gmail.com:p"])

    await feed(make_message(1, 101, "/start"))
    await feed(make_callback(2, 101, "p:open:1"))
    await feed(make_callback(3, 101, "buy:1"))
    await feed(make_callback(4, 101, "pay:1:balance"))

    orders = await app.repo.list_orders()
    assert orders[0]["status"] == "delivered"
    assert "bal@gmail.com:p" in app.api.last_text(101)
    user = await app.repo.get_user(101)
    assert user["balance_kop"] == 50000 - 4900


async def test_promo_discount(app, feed):
    await app.repo.create_promo("TEST10", "percent", 10)
    await app.repo.add_stock(1, ["promo@gmail.com:1"])

    await feed(make_message(1, 100, "/start"))
    await feed(make_callback(2, 100, "m:promo"))
    await feed(make_message(3, 100, "test10"))
    assert "применён" in app.api.last_text(100)

    await feed(make_callback(4, 100, "p:open:1"))
    await feed(make_callback(5, 100, "buy:1"))
    assert "TEST10" not in app.api.last_text(100)
    assert "Скидка по промокоду" in app.api.last_text(100)

    await feed(make_callback(6, 100, "pay:1:crypto"))
    order = (await app.repo.list_orders())[0]
    assert order["discount_kop"] == 490
    assert order["total_kop"] == 4410


async def test_out_of_stock(app, feed):
    await feed(make_message(1, 100, "/start"))
    await feed(make_callback(2, 100, "p:open:1"))
    assert "закончился" in app.api.last_text(100)
    buttons = keyboard_buttons(app.api.last_keyboard(100))
    assert any(button.get("callback_data") == "watch:1:1" for button in buttons)


async def test_admin_panel_denied_for_user(app, feed):
    await feed(make_message(1, 100, "/admin"))
    assert "только администраторам" in app.api.last_text(100)


async def test_admin_add_stock_and_export(app, feed):
    await feed(make_message(1, 1, "/admin"))
    assert "Админ-панель" in app.api.last_text(1)

    await feed(make_callback(2, 1, "ad:stock"))
    assert "Склад" in app.api.last_text(1)

    await feed(make_callback(3, 1, "ad:stock:1"))
    await feed(make_callback(4, 1, "ad:stock:1:add"))
    await feed(
        make_message(5, 1, "new1@gmail.com:q1\nnew2@gmail.com:q2\nплохая строка")
    )
    assert "Добавлено" in app.api.last_text(1)
    assert await app.repo.available_count(1) == 2

    await feed(make_callback(6, 1, "ad:stock:1:list"))
    assert "new" not in app.api.last_text(1) or "***" in app.api.last_text(1)

    await feed(make_callback(7, 1, "ad:export:orders"))
    assert any(item["method"] == "sendDocument" for item in app.api.messages)


async def test_admin_product_lifecycle(app, feed):
    await feed(make_message(1, 1, "/admin"))
    await feed(make_callback(2, 1, "ad:prod:add"))
    await feed(make_message(3, 1, "Gmail Premium"))
    await feed(make_message(4, 1, "990"))
    await feed(make_message(5, 1, "Описание премиум"))

    products = await app.repo.list_products()
    created = [p for p in products if p["title"] == "Gmail Premium"]
    assert created and created[0]["price_kop"] == 99000

    product_id = created[0]["id"]
    await feed(make_callback(6, 1, f"ad:prod:{product_id}:edit:price"))
    await feed(make_message(7, 1, "1290"))
    assert (await app.repo.get_product(product_id))["price_kop"] == 129000

    await feed(make_callback(8, 1, f"ad:prod:{product_id}:toggle"))
    assert (await app.repo.get_product(product_id))["is_active"] == 0


async def test_admin_settings_toggle(app, feed):
    await feed(make_message(1, 1, "/admin"))
    await feed(make_callback(2, 1, "ad:settings"))
    assert "Настройки" in app.api.last_text(1)

    await feed(make_callback(3, 1, "ad:set:payments_crypto"))
    assert app.settings.get_bool("payments_crypto") is False
    await feed(make_callback(4, 1, "ad:set:payments_crypto"))
    assert app.settings.get_bool("payments_crypto") is True


async def test_admin_user_balance_and_ban(app, feed):
    await app.repo.ensure_user(555, "vasya", "Вася")
    await feed(make_message(1, 1, "/admin"))
    await feed(make_callback(2, 1, "ad:user:555"))
    assert "Пользователь" in app.api.last_text(1)

    await feed(make_callback(3, 1, "ad:user:555:balance"))
    await feed(make_message(4, 1, "500"))
    assert (await app.repo.get_user(555))["balance_kop"] == 50000

    await feed(make_callback(5, 1, "ad:user:555:ban"))
    assert (await app.repo.get_user(555))["is_banned"] == 1

    await feed(make_message(6, 555, "/start"))
    assert "ограничен" in app.api.last_text(555)


async def test_broadcast_flow(app, feed):
    await app.repo.ensure_user(555, "vasya", "Вася")
    await feed(make_message(1, 1, "/admin"))
    await feed(make_callback(2, 1, "ad:broadcast"))
    await feed(make_message(3, 1, "Привет всем!"))
    assert "Предпросмотр" in app.api.last_text(1)
    await feed(make_callback(4, 1, "ad:bc:send"))
    assert any("Привет всем!" == text for text in app.api.texts(555))


async def test_webhook_settles_order(app):
    await app.repo.add_stock(1, ["wh@gmail.com:pass"])
    order = await app.repo.create_order(100, product_id=1, qty=1, total_kop=4900, method="crypto")
    await app.repo.reserve_stock(1, 1, order["id"], 600)
    await app.repo.set_order_payment(
        order["id"], method="crypto", provider="crypto", external_id=f"mock-{order['id']}", pay_url=None
    )

    provider = app.payments.providers["crypto"]
    provider.verify_webhook = lambda headers, body: True
    provider.parse_webhook = lambda body: (f"mock-{order['id']}", "paid")

    status, payload = await app.payments.handle_webhook("crypto", {}, {})
    assert status == 200 and payload["ok"] is True
    fresh = await app.repo.get_order(order["id"])
    assert fresh["status"] == "delivered"
    assert "wh@gmail.com:pass" in fresh["credentials"]


async def test_referral_bonus(app, feed):
    await app.repo.ensure_user(900, "referrer", "Реферер")
    await app.repo.add_stock(1, ["ref@gmail.com:1"])
    await feed(make_message(1, 800, "/start ref900"))
    assert (await app.repo.get_user(800))["referrer_id"] == 900

    await feed(make_callback(2, 800, "p:open:1"))
    await feed(make_callback(3, 800, "buy:1"))
    await feed(make_callback(4, 800, "pay:1:crypto"))
    order = (await app.repo.list_orders())[0]
    await feed(make_callback(5, 800, f"ord:mock:{order['id']}"))

    referrer = await app.repo.get_user(900)
    assert referrer["balance_kop"] == 490  # 10% от 4900
