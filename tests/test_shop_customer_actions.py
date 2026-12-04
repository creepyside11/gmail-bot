"""Проверки закрытых промокодов и разовых подписок на поступление."""
from dataclasses import replace

from aiohttp.test_utils import TestClient, TestServer

from app.services.restock import send_restock
from app.webhook import WebhookServer
from tests.conftest import make_callback, make_message
from tests.test_miniapp import signed_init_data


async def test_private_promo_flows_from_miniapp_into_checkout(app, feed):
    app.config = replace(app.config, mini_app_url="https://baltikamarket.bothost.tech/miniapp/")
    code = "CHANNEL20"
    await app.repo.create_promo(code, "percent", 20)
    await app.repo.add_stock(1, ["item@example.invalid:dummy"])
    headers = {"X-Telegram-Init-Data": signed_init_data(100, app.config.bot_token)}
    async with TestClient(TestServer(WebhookServer(app).build_app())) as client:
        public = await client.get("/miniapp/api/catalog")
        assert code not in await public.text()
        anonymous = await client.post("/miniapp/api/promo", json={"code": code})
        assert anonymous.status == 401
        result = await client.post("/miniapp/api/promo", json={"code": code}, headers=headers)
        assert await result.json() == {"applied": True}
        account = await client.get("/miniapp/api/account", headers=headers)
        assert code not in await account.text()
        assert (await account.json())["promo_applied"] is True
        assert await app.repo.selected_promo(101) is None

    await feed(make_message(1, 100, "/start product_1"))
    await feed(make_callback(2, 100, "buy:1"))
    assert "39,20 ₽" in app.api.last_text(100)
    assert code not in app.api.last_text(100)
    await app.repo.adjust_balance(100, 4900)
    await feed(make_callback(3, 100, "pay:1:balance"))
    assert (await app.repo.last_order(100))["total_kop"] == 3920
    assert await app.repo.selected_promo(100) is None


async def test_restock_shared_between_miniapp_and_bot(app, feed):
    app.config = replace(app.config, mini_app_url="https://baltikamarket.bothost.tech/miniapp/")
    headers = {"X-Telegram-Init-Data": signed_init_data(100, app.config.bot_token)}
    async with TestClient(TestServer(WebhookServer(app).build_app())) as client:
        for _ in range(2):
            response = await client.post(
                "/miniapp/api/restock", json={"product_id": 1, "enabled": True}, headers=headers
            )
            assert await response.json() == {"subscribed": True}
        await feed(make_callback(1, 100, "p:open:1"))
        assert app.api.last_keyboard(100)["inline_keyboard"][0][0]["callback_data"] == "watch:1:0"

        await feed(make_callback(2, 100, "watch:1:0"))
        account = await client.get("/miniapp/api/account", headers=headers)
        assert (await account.json())["restock_subscriptions"] == []
        await feed(make_callback(3, 100, "watch:1:1"))
        await send_restock(app)
        assert not any("снова в наличии" in text for text in app.api.texts(100))

        await app.repo.add_stock(1, ["item@example.invalid:dummy"])
        await send_restock(app)
        await send_restock(app)
        assert sum("снова в наличии" in text for text in app.api.texts(100)) == 1
        account = await client.get("/miniapp/api/account", headers=headers)
        assert (await account.json())["restock_subscriptions"] == []
