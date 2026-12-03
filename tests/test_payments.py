"""Тесты платёжных провайдеров на локальном aiohttp-сервере."""
from __future__ import annotations

import aiohttp
import pytest
from aiohttp import web
from aiohttp.test_utils import TestServer

from app.services.payments.base import PaymentError
from app.services.payments.crypto import CryptoPayProvider
from app.services.payments.platega import PlategaProvider


@pytest.fixture
async def session():
    client = aiohttp.ClientSession()
    yield client
    await client.close()


async def test_crypto_create_and_status(session):
    captured: list[dict] = []

    async def create_invoice(request: web.Request) -> web.Response:
        captured.append(await request.json())
        assert request.headers["Crypto-Pay-API-Token"] == "tok-123"
        return web.json_response(
            {
                "ok": True,
                "result": {
                    "invoice_id": 777,
                    "status": "active",
                    "bot_invoice_url": "https://t.me/CryptoBot?start=IV777",
                    "pay_url": "https://pay.crypt.bot/777",
                },
            }
        )

    async def get_invoices(request: web.Request) -> web.Response:
        payload = await request.json()
        assert payload["invoice_ids"] == "777"
        return web.json_response(
            {"ok": True, "result": {"items": [{"invoice_id": 777, "status": "paid"}]}}
        )

    server_app = web.Application()
    server_app.router.add_post("/api/createInvoice", create_invoice)
    server_app.router.add_post("/api/getInvoices", get_invoices)
    server = TestServer(server_app)
    await server.start_server()
    base = str(server.make_url("")).rstrip("/")

    provider = CryptoPayProvider(
        token="tok-123", session=session, api_base=f"{base}/api", currency_type="fiat", fiat="RUB"
    )
    result = await provider.create(
        order_code="42",
        amount_kop=149050,
        description="Заказ #42",
        user_tg_id=100,
        username="buyer",
        return_url="https://t.me/test_shop_bot?start=paid_42",
        fail_url="https://t.me/test_shop_bot?start=fail_42",
    )
    assert result.external_id == "777"
    assert result.pay_url == "https://t.me/CryptoBot?start=IV777"
    sent = captured[0]
    assert sent["currency_type"] == "fiat"
    assert sent["fiat"] == "RUB"
    assert sent["amount"] == "1490.50"
    assert sent["payload"] == "42"
    assert sent["paid_btn_url"].endswith("paid_42")

    assert await provider.status("777") == "paid"

    assert provider.verify_webhook({"Crypto-Pay-API-Token": "tok-123"}, {}) is True
    assert provider.verify_webhook({"Crypto-Pay-API-Token": "wrong"}, {}) is False
    external_id, status = provider.parse_webhook(
        {"update_type": "invoice_paid", "payload": {"invoice_id": 777}}
    )
    assert (external_id, status) == ("777", "paid")

    await server.close()


async def test_crypto_fiat_fallback(session):
    calls: list[dict] = []

    async def create_invoice(request: web.Request) -> web.Response:
        body = await request.json()
        calls.append(body)
        if "currency_type" in body:
            return web.json_response(
                {"ok": False, "error": {"name": "FIAT_NOT_SUPPORTED"}}, status=400
            )
        return web.json_response(
            {
                "ok": True,
                "result": {
                    "invoice_id": 9,
                    "status": "active",
                    "bot_invoice_url": "https://t.me/CryptoBot?start=IV9",
                },
            }
        )

    server_app = web.Application()
    server_app.router.add_post("/api/createInvoice", create_invoice)
    server = TestServer(server_app)
    await server.start_server()
    base = str(server.make_url("")).rstrip("/")

    provider = CryptoPayProvider(
        token="tok",
        session=session,
        api_base=f"{base}/api",
        currency_type="fiat",
        rub_rate=100.0,
    )
    result = await provider.create(
        order_code="1",
        amount_kop=10000,
        description="d",
        user_tg_id=1,
        username=None,
        return_url="https://t.me/bot",
        fail_url="https://t.me/bot",
    )
    assert result.external_id == "9"
    assert calls[0]["currency_type"] == "fiat"
    assert calls[1]["asset"] == "USDT"
    assert calls[1]["amount"] == "1.00"
    await server.close()


async def test_crypto_error(session):
    async def create_invoice(request: web.Request) -> web.Response:
        return web.json_response({"ok": False, "error": {"name": "BAD"}}, status=400)

    server_app = web.Application()
    server_app.router.add_post("/api/createInvoice", create_invoice)
    server = TestServer(server_app)
    await server.start_server()
    base = str(server.make_url("")).rstrip("/")
    provider = CryptoPayProvider(
        token="tok", session=session, api_base=f"{base}/api", currency_type="crypto"
    )
    with pytest.raises(PaymentError):
        await provider.create(
            order_code="1",
            amount_kop=1000,
            description="d",
            user_tg_id=1,
            username=None,
            return_url="https://t.me/bot",
            fail_url="https://t.me/bot",
        )
    await server.close()


async def test_platega_create_status_refund(session):
    captured: list[dict] = []

    async def process(request: web.Request) -> web.Response:
        captured.append(await request.json())
        assert request.headers["X-MerchantId"] == "merchant-1"
        assert request.headers["X-Secret"] == "secret-1"
        return web.json_response(
            {
                "transactionId": "tx-1",
                "redirect": "https://pay.example/form?qrsbp",
                "status": "PENDING",
            }
        )

    async def status(request: web.Request) -> web.Response:
        return web.json_response({"id": "tx-1", "status": "CONFIRMED"})

    async def cancel(request: web.Request) -> web.Response:
        return web.json_response({"transactionId": "tx-1", "accepted": True, "message": None})

    server_app = web.Application()
    server_app.router.add_post("/transaction/process", process)
    server_app.router.add_get("/transaction/{id}", status)
    server_app.router.add_post("/transaction/{id}/cancel", cancel)
    server = TestServer(server_app)
    await server.start_server()
    base = str(server.make_url("")).rstrip("/")

    provider = PlategaProvider(
        merchant_id="merchant-1",
        secret="secret-1",
        session=session,
        api_base=base,
        method_int=2,
        code="sbp",
    )
    result = await provider.create(
        order_code="77",
        amount_kop=299900,
        description="Заказ #77",
        user_tg_id=555,
        username="buyer",
        return_url="https://t.me/bot?start=paid_77",
        fail_url="https://t.me/bot?start=fail_77",
    )
    assert result.external_id == "tx-1"
    assert result.pay_url.startswith("https://pay.example")
    body = captured[0]
    assert body["paymentMethod"] == 2
    assert body["paymentDetails"] == {"amount": 2999.0, "currency": "RUB"}
    assert body["metadata"]["user_email"] == "555@telegram.org"
    assert body["payload"] == "77"

    assert await provider.status("tx-1") == "paid"
    ok, message = await provider.refund("tx-1")
    assert ok is True

    assert provider.verify_webhook({"X-MerchantId": "merchant-1", "X-Secret": "secret-1"}, {}) is True
    assert provider.verify_webhook({"X-MerchantId": "merchant-1", "X-Secret": "nope"}, {}) is False
    assert provider.parse_webhook({"id": "tx-1", "status": "CONFIRMED"}) == ("tx-1", "paid")
    assert provider.parse_webhook({"id": "tx-1", "status": "CANCELED"}) == ("tx-1", "canceled")
    await server.close()


async def test_platega_http_error(session):
    async def process(request: web.Request) -> web.Response:
        return web.json_response({"code": "Auth:GEN_1001", "message": "Access denied."}, status=401)

    server_app = web.Application()
    server_app.router.add_post("/transaction/process", process)
    server = TestServer(server_app)
    await server.start_server()
    base = str(server.make_url("")).rstrip("/")
    provider = PlategaProvider(merchant_id="m", secret="s", session=session, api_base=base)
    with pytest.raises(PaymentError) as excinfo:
        await provider.create(
            order_code="1",
            amount_kop=1000,
            description="d",
            user_tg_id=1,
            username=None,
            return_url="https://t.me/bot",
            fail_url="https://t.me/bot",
        )
    assert "401" in str(excinfo.value)
    await server.close()
