"""Демо-провайдер: оплата подтверждается вручную (для тестов без ключей)."""
from __future__ import annotations

from app.services.payments.base import CreatedPayment, PaymentProvider


class MockProvider(PaymentProvider):
    def __init__(self, code: str, title: str, emoji: str = "🧪") -> None:
        self.code = code
        self.title = title
        self.emoji = emoji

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
        return CreatedPayment(
            provider=self.code,
            external_id=f"mock-{order_code}",
            pay_url=None,
            status="pending",
            raw={"mock": True, "amount_kop": amount_kop},
        )

    async def status(self, external_id: str) -> str:
        return "pending"

    async def refund(self, external_id: str) -> tuple[bool, str]:
        return True, "Демо-возврат выполнен"

    def verify_webhook(self, headers: dict[str, str], body: dict) -> bool:
        return False
