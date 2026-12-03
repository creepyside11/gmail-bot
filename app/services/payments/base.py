"""Базовые типы платёжных провайдеров."""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any


class PaymentError(Exception):
    def __init__(self, provider: str, message: str, raw: Any = None) -> None:
        self.provider = provider
        self.message = message
        self.raw = raw
        super().__init__(f"{provider}: {message}")


@dataclass
class CreatedPayment:
    provider: str
    external_id: str
    pay_url: str | None = None
    status: str = "pending"
    raw: dict = field(default_factory=dict)


class PaymentProvider:
    """Интерфейс провайдера. Статусы: pending | paid | canceled."""

    code: str = "base"
    title: str = "Платёж"
    emoji: str = "💳"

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
        raise NotImplementedError

    async def status(self, external_id: str) -> str:
        raise NotImplementedError

    async def refund(self, external_id: str) -> tuple[bool, str]:
        return False, "Возврат не поддерживается этим провайдером"

    def verify_webhook(self, headers: dict[str, str], body: dict) -> bool:
        return False

    def parse_webhook(self, body: dict) -> tuple[str | None, str]:
        return None, "pending"
