"""Кэшированные настройки магазина."""
from __future__ import annotations

import logging
from typing import Any

from app.db.repo import DEFAULT_SETTINGS

log = logging.getLogger(__name__)

# Настройки, которые можно менять из админки: (ключ, заголовок, тип)
EDITABLE_SETTINGS: list[tuple[str, str, str]] = [
    ("shop_name", "Название магазина", "text"),
    ("support_username", "Юзернейм поддержки", "username"),
    ("welcome_text", "Приветственный текст", "longtext"),
    ("faq_text", "Текст FAQ", "longtext"),
    ("referral_percent", "Реферальный процент", "int"),
    ("min_topup_kop", "Мин. пополнение (₽)", "money"),
    ("order_ttl_minutes", "Время жизни счёта (мин)", "int"),
    ("usdt_rub_rate", "Курс USDT → RUB", "float"),
    ("low_stock_threshold", "Порог «мало товара»", "int"),
    ("payments_crypto", "Оплата криптой", "bool"),
    ("payments_sbp", "Оплата СБП", "bool"),
    ("payments_card", "Оплата картой", "bool"),
    ("payments_balance", "Оплата с баланса", "bool"),
    ("topup_enabled", "Пополнение баланса", "bool"),
    ("promo_enabled", "Промокоды", "bool"),
    ("mock_payments", "Демо-платежи", "bool"),
    ("notify_admins", "Уведомлять админов о продажах", "bool"),
    ("auto_delivery", "Автовыдача", "bool"),
    ("maintenance", "Режим обслуживания", "bool"),
]


class Settings:
    def __init__(self, repo: Any) -> None:
        self.repo = repo
        self._cache: dict[str, str] = dict(DEFAULT_SETTINGS)

    async def load(self) -> None:
        self._cache = await self.repo.all_settings()

    def get(self, key: str, default: str = "") -> str:
        value = self._cache.get(key)
        return default if value is None else str(value)

    def get_int(self, key: str, default: int = 0) -> int:
        try:
            return int(float(self.get(key, str(default)) or default))
        except (TypeError, ValueError):
            return default

    def get_float(self, key: str, default: float = 0.0) -> float:
        try:
            return float(self.get(key, str(default)) or default)
        except (TypeError, ValueError):
            return default

    def get_bool(self, key: str, default: bool = False) -> bool:
        raw = self.get(key, "1" if default else "0").strip().lower()
        return raw in {"1", "true", "yes", "on", "да"}

    async def set(self, key: str, value: str) -> None:
        await self.repo.set_setting(key, value)
        self._cache[key] = str(value)

    def all(self) -> dict[str, str]:
        return dict(self._cache)
