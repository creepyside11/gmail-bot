"""Crypto Pay API (@CryptoBot) — приём криптовалюты."""
from __future__ import annotations

import asyncio
import logging
from typing import Any

import aiohttp

from app.services.payments.base import CreatedPayment, PaymentError, PaymentProvider

log = logging.getLogger(__name__)

STATUS_MAP = {"active": "pending", "paid": "paid", "expired": "canceled"}


class CryptoPayProvider(PaymentProvider):
    code = "crypto"
    title = "Криптовалюта"
    emoji = "🪙"

    def __init__(
        self,
        token: str,
        session: aiohttp.ClientSession,
        api_base: str = "https://pay.crypt.bot/api",
        currency_type: str = "fiat",
        fiat: str = "RUB",
        asset: str = "USDT",
        rub_rate: float = 95.0,
    ) -> None:
        self.token = token
        self.session = session
        self.api_base = api_base.rstrip("/")
        self.currency_type = currency_type
        self.fiat = fiat
        self.asset = asset
        self.rub_rate = rub_rate

    # ------------------------------------------------------------------
    async def _call(self, method: str, **payload: Any) -> dict:
        url = f"{self.api_base}/{method}"
        headers = {"Crypto-Pay-API-Token": self.token}
        try:
            async with self.session.post(url, json=payload, headers=headers, timeout=aiohttp.ClientTimeout(total=30)) as response:
                data = await response.json(content_type=None)
        except (aiohttp.ClientError, asyncio.TimeoutError) as error:
            raise PaymentError(self.code, f"сеть недоступна: {error}") from error
        except Exception as error:  # некорректный JSON/ответ
            raise PaymentError(self.code, f"некорректный ответ API: {error}") from error
        if not data.get("ok"):
            error = data.get("error") or {}
            raise PaymentError(self.code, str(error.get("name") or error.get("message") or data))
        return data.get("result") or {}

    # ------------------------------------------------------------------
    def _amount_payload(self, amount_kop: int) -> dict:
        rub = amount_kop / 100
        if self.currency_type == "crypto":
            rate = self.rub_rate or 95.0
            return {"asset": self.asset, "amount": f"{rub / rate:.2f}"}
        return {"currency_type": "fiat", "fiat": self.fiat, "amount": f"{rub:.2f}"}

    async def create(
        self,
        *,
        order_code: str,
        amount_kop: int,
        description: str,
        user_tg_id: int,
        username: str | None,
        return_url: str,
        fail_url: str,
    ) -> CreatedPayment:
        payload: dict[str, Any] = {
            "description": description[:1024],
            "payload": str(order_code)[:4096],
            "paid_btn_name": "callback",
            "paid_btn_url": return_url,
            "expires_in": 3600,
        }
        payload.update(self._amount_payload(amount_kop))
        try:
            result = await self._call("createInvoice", **payload)
        except PaymentError as error:
            # Фолбэк: если фиатный счёт не поддержан — выставляем в USDT по курсу
            if self.currency_type != "crypto":
                log.warning("Crypto Pay: фиатный счёт не удался (%s), пробуем USDT", error.message)
                fallback = dict(payload)
                fallback.pop("currency_type", None)
                fallback.pop("fiat", None)
                rub = amount_kop / 100
                rate = self.rub_rate or 95.0
                fallback.update({"asset": self.asset, "amount": f"{rub / rate:.2f}"})
                result = await self._call("createInvoice", **fallback)
            else:
                raise
        invoice_id = str(result.get("invoice_id") or "")
        pay_url = (
            result.get("bot_invoice_url")
            or result.get("mini_app_invoice_url")
            or result.get("pay_url")
            or ""
        )
        if not invoice_id or not pay_url:
            raise PaymentError(self.code, "Crypto Pay не вернул ссылку на оплату", result)
        return CreatedPayment(
            provider=self.code,
            external_id=invoice_id,
            pay_url=pay_url,
            status="pending",
            raw=result,
        )

    async def status(self, external_id: str) -> str:
        result = await self._call("getInvoices", invoice_ids=str(external_id))
        items = result.get("items") or []
        if not items:
            return "pending"
        return STATUS_MAP.get(str(items[0].get("status")), "pending")

    async def refund(self, external_id: str) -> tuple[bool, str]:
        return False, "Crypto Pay не поддерживает возврат по счёту — верните средства вручную"

    # ------------------------------------------------------------------
    def verify_webhook(self, headers: dict[str, str], body: dict) -> bool:
        token = headers.get("crypto-pay-api-token") or headers.get("Crypto-Pay-API-Token")
        return bool(self.token) and token == self.token

    def parse_webhook(self, body: dict) -> tuple[str | None, str]:
        if body.get("update_type") != "invoice_paid":
            return None, "pending"
        invoice = body.get("payload") or {}
        external_id = invoice.get("invoice_id")
        if external_id is None:
            return None, "pending"
        return str(external_id), "paid"
