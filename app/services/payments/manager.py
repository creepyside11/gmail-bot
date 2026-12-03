"""Менеджер платежей: создание счетов, опрос статусов, вебхуки."""
from __future__ import annotations

import asyncio
import logging
from typing import Any

import aiohttp

from app.core.keyboards import Keyboard, btn
from app.services.notify import notify_admins, notify_user
from app.services.orders import finalize_payment
from app.services.payments.base import CreatedPayment, PaymentError, PaymentProvider
from app.services.payments.crypto import CryptoPayProvider
from app.services.payments.mock import MockProvider
from app.services.payments.platega import METHOD_CARD, METHOD_SBP, PlategaProvider
from app.utils import now_ts

log = logging.getLogger(__name__)

METHOD_META = {
    "crypto": ("🪙", "Криптовалюта", "USDT · BTC · TON через @CryptoBot"),
    "sbp": ("🏦", "СБП", "Оплата по QR-коду через СБП"),
    "card": ("💳", "Банковская карта", "Visa · MasterCard · МИР"),
}


class PaymentManager:
    def __init__(self, app: Any) -> None:
        self.app = app
        self.config = app.config
        self.repo = app.repo
        self.settings = app.settings
        self.session: aiohttp.ClientSession | None = None
        self.providers: dict[str, PaymentProvider] = {}
        self.mock = False
        self._stop = asyncio.Event()
        self._low_stock_sent: dict[int, int] = {}
        self._tasks: list[asyncio.Task] = []

    # ------------------------------------------------------------------
    async def setup(self) -> None:
        if self.session is None or self.session.closed:
            self.session = aiohttp.ClientSession(
                timeout=aiohttp.ClientTimeout(total=35),
                headers={"User-Agent": "gmail-shop-bot/1.0"},
            )
        self.mock = bool(self.config.mock_payments or self.settings.get_bool("mock_payments"))
        self.providers = {}

        if self.mock:
            self.providers = {
                "crypto": MockProvider("crypto", "Криптовалюта", "🪙"),
                "sbp": MockProvider("sbp", "СБП", "🏦"),
                "card": MockProvider("card", "Банковская карта", "💳"),
            }
            log.warning("Включён ДЕМО-режим платежей — реальные деньги не списываются")
            return

        if self.config.has_crypto:
            rate = self.config.crypto_rub_rate or self.settings.get_float("usdt_rub_rate", 95)
            self.providers["crypto"] = CryptoPayProvider(
                token=self.config.crypto_token,
                session=self.session,
                api_base=self.config.crypto_api_base,
                currency_type=self.config.crypto_currency_type,
                fiat=self.config.crypto_fiat,
                asset=self.config.crypto_asset,
                rub_rate=rate,
            )
        if self.config.has_platega:
            common = dict(
                merchant_id=self.config.platega_merchant_id,
                secret=self.config.platega_secret,
                session=self.session,
                api_base=self.config.platega_api_base,
            )
            self.providers["sbp"] = PlategaProvider(
                method_int=METHOD_SBP, code="sbp", title="СБП", emoji="🏦", **common
            )
            self.providers["card"] = PlategaProvider(
                method_int=METHOD_CARD, code="card", title="Банковская карта", emoji="💳", **common
            )

    async def close(self) -> None:
        self._stop.set()
        for task in self._tasks:
            task.cancel()
        for task in self._tasks:
            try:
                await task
            except (asyncio.CancelledError, Exception):
                pass
        self._tasks.clear()
        if self.session and not self.session.closed:
            await self.session.close()
            self.session = None

    # ------------------------------------------------------------------
    def available_methods(self) -> list[dict]:
        methods: list[dict] = []
        flags = {
            "crypto": "payments_crypto",
            "sbp": "payments_sbp",
            "card": "payments_card",
        }
        for code, flag in flags.items():
            if not self.settings.get_bool(flag, True):
                continue
            if code not in self.providers:
                continue
            emoji, title, hint = METHOD_META[code]
            methods.append(
                {"code": code, "emoji": emoji, "title": title, "hint": hint, "provider": self.providers[code]}
            )
        return methods

    def balance_enabled(self) -> bool:
        return self.settings.get_bool("payments_balance", True)

    def method_title(self, code: str) -> str:
        if code == "balance":
            return "Баланс"
        if code == "mock":
            return "Демо-оплата"
        emoji, title, _ = METHOD_META.get(code, ("💳", code, ""))
        return f"{title}"

    def bot_link(self, payload: str = "") -> str:
        username = getattr(self.app, "bot_username", "") or ""
        if not username:
            return "https://t.me/"
        return f"https://t.me/{username}?start={payload}" if payload else f"https://t.me/{username}"

    # ------------------------------------------------------------------
    async def create_for_order(self, order: dict, user: dict | None = None) -> CreatedPayment:
        provider = self.providers.get(str(order.get("method") or ""))
        if provider is None:
            raise PaymentError(str(order.get("method")), "Способ оплаты недоступен")

        return_url = self.config.payment_return_url or self.bot_link(f"paid_{order['id']}")
        fail_url = self.config.payment_failed_url or self.bot_link(f"fail_{order['id']}")
        username = (user or {}).get("username")
        description = f"Заказ #{order['id']} — {order.get('product_title') or 'покупка'}"
        if order.get("kind") == "topup":
            description = f"Пополнение баланса #{order['id']}"

        result = await provider.create(
            order_code=str(order["id"]),
            amount_kop=int(order["total_kop"]),
            description=description,
            user_tg_id=int(order["user_id"]),
            username=username,
            return_url=return_url,
            fail_url=fail_url,
        )
        await self.repo.set_order_payment(
            int(order["id"]),
            method=str(order["method"]),
            provider=provider.code,
            external_id=result.external_id,
            pay_url=result.pay_url,
        )
        await self.repo.log_payment(
            int(order["id"]), provider.code, result.external_id, int(order["total_kop"]), "pending", result.raw
        )
        return result

    async def check_order(self, order: dict) -> str:
        provider = self.providers.get(str(order.get("method") or ""))
        external_id = order.get("external_id")
        if provider is None or not external_id:
            return "pending"
        try:
            status = await provider.status(str(external_id))
        except PaymentError as error:
            log.warning("Проверка платежа по заказу %s не удалась: %s", order["id"], error)
            return "pending"
        if status == "paid":
            await self.repo.log_payment(
                int(order["id"]), provider.code, str(external_id), int(order["total_kop"] or 0), "paid"
            )
            await finalize_payment(self.app, order)
        return status

    async def confirm_manual(self, order: dict) -> bool:
        """Ручное подтверждение оплаты (демо-режим или админ)."""
        return await finalize_payment(self.app, order)

    # ------------------------------------------------------------------
    async def handle_webhook(self, code: str, headers: dict[str, str], body: dict) -> tuple[int, dict]:
        provider = self.providers.get(code)
        if provider is None:
            return 404, {"ok": False, "error": "unknown provider"}
        if not provider.verify_webhook(headers, body):
            log.warning("Отклонён вебхук %s: неверная подпись", code)
            return 403, {"ok": False, "error": "invalid signature"}
        external_id, status = provider.parse_webhook(body)
        if external_id and status == "paid":
            order = await self.repo.get_order_by_external(external_id)
            if order:
                await self.repo.log_payment(
                    int(order["id"]), provider.code, external_id, int(order["total_kop"] or 0), "paid", body
                )
                await finalize_payment(self.app, order)
            else:
                log.warning("Вебхук %s: заказ для %s не найден", code, external_id)
        return 200, {"ok": True}

    # ------------------------------------------------------------------
    async def poll_loop(self) -> None:
        interval = max(3, int(self.config.payment_poll_interval))
        while not self._stop.is_set():
            try:
                orders = await self.repo.orders_to_check(limit=100)
                for order in orders:
                    await self.check_order(order)
            except asyncio.CancelledError:
                raise
            except Exception:
                log.exception("Ошибка в цикле проверки платежей")
            try:
                await asyncio.wait_for(self._stop.wait(), timeout=interval)
            except asyncio.TimeoutError:
                continue

    async def cleanup_loop(self) -> None:
        interval = max(15, int(self.config.reservation_cleanup_interval))
        while not self._stop.is_set():
            try:
                expired = await self.repo.expire_pending_orders()
                for order in expired:
                    if order.get("kind") == "topup":
                        continue
                    keyboard = Keyboard()
                    keyboard.row(btn("🛒 Вернуться в магазин", "m:shop"))
                    await notify_user(
                        self.app,
                        int(order["user_id"]),
                        f"⌛ <b>Заказ #{order['id']} отменён</b>\n"
                        f"Время на оплату истекло, аккаунты вернулись на склад.\n"
                        f"Если вы уже оплатили — напишите в поддержку.",
                        keyboard,
                    )
                await self.repo.expire_reservations()
                await self._check_low_stock()
            except asyncio.CancelledError:
                raise
            except Exception:
                log.exception("Ошибка в цикле очистки")
            try:
                await asyncio.wait_for(self._stop.wait(), timeout=interval)
            except asyncio.TimeoutError:
                continue

    async def _check_low_stock(self) -> None:
        threshold = self.settings.get_int("low_stock_threshold", 5)
        if threshold < 0:
            return
        now = now_ts()
        for product in await self.repo.low_stock_products(threshold):
            product_id = int(product["id"])
            if now - self._low_stock_sent.get(product_id, 0) < 3600:
                continue
            self._low_stock_sent[product_id] = now
            await notify_admins(
                self.app,
                f"📉 <b>Мало товара</b>\n"
                f"{product['title']}: осталось {product['stock_available']} шт.\n"
                f"Пополните склад, чтобы не терять продажи.",
            )

    def start(self) -> None:
        self._stop.clear()
        self._tasks = [
            asyncio.create_task(self.poll_loop(), name="payments-poll"),
            asyncio.create_task(self.cleanup_loop(), name="payments-cleanup"),
        ]
