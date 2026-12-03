"""Тесты HTTP-слоя: health, вебхук Telegram, колбэки платежей."""
from __future__ import annotations

import asyncio

import aiohttp
from aiohttp.test_utils import TestServer

from tests.conftest import make_message


async def test_health_and_auth(app):
    from app.webhook import WebhookServer

    server = WebhookServer(app)
    test_server = TestServer(server.build_app())
    await test_server.start_server()
    base = str(test_server.make_url("")).rstrip("/")

    async with aiohttp.ClientSession() as session:
        response = await session.get(f"{base}/health")
        assert response.status == 200
        payload = await response.json()
        assert payload["ok"] is True
        assert payload["bot"] == "test_shop_bot"

        # неверный секрет Telegram-вебхука
        response = await session.post(f"{base}/tg/wrong-secret", json={})
        assert response.status == 403

        # подпись платёжного колбэка не сходится
        response = await session.post(
            f"{base}/pay/platega",
            json={"id": "tx", "status": "CONFIRMED"},
            headers={"X-MerchantId": "bad", "X-Secret": "bad"},
        )
        assert response.status == 403

        # валидный вебхук Telegram
        response = await session.post(
            f"{base}/tg/{app.config.webhook_secret}",
            json=make_message(1, 100, "/start"),
        )
        assert response.status == 200
        await asyncio.sleep(0.2)
        assert "Baltika Market" in app.api.last_text(100)

    await test_server.close()


async def test_polling_loop(app):
    calls = 0

    async def fake_get_updates(offset=0, timeout=30, allowed_updates=None):
        nonlocal calls
        calls += 1
        if calls == 1:
            return [make_message(1, 100, "/start")]
        app.request_stop()
        return []

    app.api.get_updates = fake_get_updates
    await app.poll()
    await asyncio.sleep(0.2)
    assert "Baltika Market" in app.api.last_text(100)
