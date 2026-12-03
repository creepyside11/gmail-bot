"""Platega API — приём СБП и банковских карт."""
from __future__ import annotations

import asyncio
import logging
import aiohttp

from app.services.payments.base import CreatedPayment, PaymentError, PaymentProvider

log = logging.getLogger(__name__)

STATUS_MAP = {
    "PENDING": "pending",
    "CONFIRMED": "paid",
    "CANCELED": "canceled",
    "CHARGEBACKED": "canceled",
    "DISPUTED": "pending",
    "PARTIALLY_REFUNDED": "paid",
}

METHOD_SBP = 2
METHOD_CARD = 11


class PlategaProvider(PaymentProvider):
    def __init__(
        self,
        merchant_id: str,
        secret: str,
        session: aiohttp.ClientSession,
        api_base: str = "https://api.payplatform.cc",
        method_int: int = METHOD_SBP,
        code: str = "sbp",
        title: str = "СБП",
        emoji: str = "🏦",
    ) -> None:
        self.merchant_id = merchant_id
        self.secret = secret
        self.session = session
        self.api_base = api_base.rstrip("/")
        self.method_int = method_int
        self.code = code
        self.title = title
        self.emoji = emoji

    # ------------------------------------------------------------------
    @property
    def _headers(self) -> dict[str, str]:
        return {
            "X-MerchantId": self.merchant_id,
            "X-Secret": self.secret,
            "Content-Type": "application/json; charset=utf-8",
        }

    async def _request(self, http_method: str, path: str, payload: dict | None = None) -> dict:
        url = f"{self.api_base}{path}"
        try:
            async with self.session.request(
                http_method,
                url,
                json=payload,
                headers=self._headers,
                timeout=aiohttp.ClientTimeout(total=30),
            ) as response:
                text = await response.text()
                try:
                    data = await response.json(content_type=None)
                except Exception:
                    data = {}
                if response.status >= 400:
                    message = data.get("message") or data.get("code") or text[:200]
                    raise PaymentError(self.code, f"HTTP {response.status}: {message}", data)
                return data
        except (aiohttp.ClientError, asyncio.TimeoutError) as error:
            raise PaymentError(self.code, f"сеть недоступна: {error}") from error

    # ------------------------------------------------------------------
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
        payload = {
            "paymentMethod": self.method_int,
            "paymentDetails": {"amount": round(amount_kop / 100, 2), "currency": "RUB"},
            "description": description[:255],
            "return": return_url,
            "failedUrl": fail_url,
            "payload": str(order_code),
            "metadata": {
                "user_email": f"{user_tg_id}@telegram.org",
                "userId": str(user_tg_id),
                "userName": username or "",
            },
        }
        data = await self._request("POST", "/transaction/process", payload)
        transaction_id = str(data.get("transactionId") or "")
        redirect = data.get("redirect") or ""
        if not transaction_id or not redirect:
            raise PaymentError(self.code, "Platega не вернула ссылку на оплату", data)
        return CreatedPayment(
            provider=self.code,
            external_id=transaction_id,
            pay_url=redirect,
            status="pending",
            raw=data,
        )

    async def status(self, external_id: str) -> str:
        data = await self._request("GET", f"/transaction/{external_id}")
        return STATUS_MAP.get(str(data.get("status")), "pending")

    async def refund(self, external_id: str) -> tuple[bool, str]:
        try:
            data = await self._request("POST", f"/transaction/{external_id}/cancel")
        except PaymentError as error:
            return False, error.message
        if data.get("accepted") or data.get("accepted") is None:
            return True, str(data.get("message") or "Возврат принят в работу")
        return False, str(data.get("message") or "Возврат не принят")

    # ------------------------------------------------------------------
    def verify_webhook(self, headers: dict[str, str], body: dict) -> bool:
        merchant = headers.get("X-MerchantId") or headers.get("x-merchantid")
        secret = headers.get("X-Secret") or headers.get("x-secret")
        return bool(self.merchant_id) and merchant == self.merchant_id and secret == self.secret

    def parse_webhook(self, body: dict) -> tuple[str | None, str]:
        external_id = body.get("id")
        if external_id is None:
            return None, "pending"
        return str(external_id), STATUS_MAP.get(str(body.get("status")), "pending")
