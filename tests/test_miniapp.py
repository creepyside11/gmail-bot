"""Проверка доступа к витрине и данным покупателя."""
import hmac
import json
from dataclasses import replace
from urllib.parse import urlencode

import pytest
from aiohttp.test_utils import TestClient, TestServer

from app.utils import now_ts
from app.webhook import WebhookServer
from config import load_config
from tests.conftest import make_message


@pytest.mark.parametrize(("values", "url", "port"), [
    ({"DOMAIN": "baltikamarket.bothost.tech"}, "https://baltikamarket.bothost.tech/miniapp/", 3000),
    ({"PORT": "3100"}, "https://baltikamarket.bothost.tech/miniapp/", 3100),
    (
        {"DOMAIN": "baltikamarket.bothost.tech", "PORT": "3100", "MINI_APP_URL": "https://shop.example/miniapp/"},
        "https://shop.example/miniapp/",
        3100,
    ),
    ({}, "", 8080),
])
def test_miniapp_configuration(monkeypatch, values, url, port):
    for key in ("DOMAIN", "MINI_APP_URL", "BOT_ID", "PORT", "WEBHOOK_PORT"):
        monkeypatch.delenv(key, raising=False)
    monkeypatch.setenv("BOT_TOKEN", "test:token")
    for key, value in values.items():
        monkeypatch.setenv(key, value)

    config = load_config()
    assert config.mini_app_url == url
    assert config.webhook_port == port


def signed_init_data(user_id, token, *, age=0):
    fields = {
        "auth_date": str(now_ts() - age),
        "user": json.dumps({"id": user_id, "first_name": "Покупатель"}),
    }
    message = "\n".join(f"{key}={value}" for key, value in sorted(fields.items()))
    key = hmac.digest(b"WebAppData", token.encode(), "sha256")
    return urlencode({**fields, "hash": hmac.digest(key, message.encode(), "sha256").hex()})


async def test_catalog_and_private_account(app):
    app.config = replace(app.config, mini_app_url="https://baltikamarket.bothost.tech/miniapp/")
    product, hidden, *_ = await app.repo.list_products(active_only=True)
    digital_id = await app.repo.create_product("Цифровой товар", 20000, code="digital-test")
    await app.settings.set("support_username", "test_shop_support")
    await app.repo.update_product(hidden["id"], is_active=0)
    await app.repo.add_stock(product["id"], ["demo@example.invalid:preview-only"])
    await app.repo.ensure_user(100, None, "Покупатель")
    await app.repo.adjust_balance(100, 15000)
    order = await app.repo.create_order(100, product_id=product["id"], total_kop=4900)
    await app.repo.mark_delivered(order["id"], "demo@example.invalid:preview-only")
    await app.repo.ensure_user(101, None, "Другой покупатель")
    other = await app.repo.create_order(101, product_id=product["id"], total_kop=9900)

    webapp = WebhookServer(app, telegram_webhook=False).build_app()
    async with TestClient(TestServer(webapp)) as client:
        for path in ("/", "/miniapp/", "/miniapp/assets/baltika-logo.webp", "/miniapp/assets/gmail-fresh.webp", "/health"):
            assert (await client.get(path)).status == 200
        assert (await client.post("/tg/change-me", json={})).status == 404

        response = await client.get("/miniapp/api/catalog")
        catalog = await response.json()
        assert {item["id"] for item in catalog["products"]} == {product["id"], 3, digital_id}
        assert catalog["products"][0]["stock"] == 1
        assert catalog["products"][0]["art"] == "mail"
        assert catalog["products"][-1]["art"] == "generic"
        assert catalog["support_username"] == "test_shop_support"
        assert "preview-only" not in await response.text()

        path = "/miniapp/api/account"
        token = app.config.bot_token
        for invalid in ("", signed_init_data(100, "other-token"), signed_init_data(100, token, age=90000)):
            assert (await client.get(path, headers={"X-Telegram-Init-Data": invalid})).status == 401

        headers = {"X-Telegram-Init-Data": signed_init_data(100, token)}
        response = await client.get(path, headers=headers)
        account = await response.json()
        assert response.headers["Cache-Control"] == "no-store"
        assert account["balance_kop"] == 15000
        assert [item["id"] for item in account["orders"]] == [order["id"]]
        assert "preview-only" not in await response.text()

        await app.repo.set_ban(100, True)
        assert (await client.get(path, headers=headers)).status == 403
        assert other["id"] != order["id"]


async def test_bot_links_open_product_and_protect_order(app, feed):
    app.config = replace(app.config, mini_app_url="https://baltikamarket.bothost.tech/miniapp/")
    await feed(make_message(1, 100, "/start"))
    first_button = app.api.last_keyboard(100)["inline_keyboard"][0][0]
    assert first_button["web_app"]["url"] == app.config.mini_app_url

    product = (await app.repo.list_products(active_only=True))[0]
    await app.repo.add_stock(product["id"], ["demo@example.invalid:preview-only"])
    await feed(make_message(2, 100, f"/start product_{product['id']}"))
    assert any(
        item.get("callback_data") == f"buy:{product['id']}"
        for row in app.api.last_keyboard(100)["inline_keyboard"]
        for item in row
    )

    order = await app.repo.create_order(100, product_id=product["id"])
    await feed(make_message(3, 101, f"/start order_{order['id']}"))
    assert "Заказ не найден" in app.api.last_text(101)
    await feed(make_message(4, 100, f"/start order_{order['id']}"))
    assert f"Заказ #{order['id']}" in app.api.last_text(100)
