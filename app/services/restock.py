"""Одно уведомление после появления товара, по запросу покупателя."""
from __future__ import annotations

import asyncio
import logging

from app.core.api import TelegramError
from app.core.keyboards import Keyboard, btn
from app.utils import h, now_ts

log = logging.getLogger(__name__)


class RestockError(Exception):
    pass


async def set_subscription(app, user_id: int, product_id: int, enabled: bool) -> None:
    db = app.repo.db
    if not enabled:
        await db.execute(
            "DELETE FROM restock_subscriptions WHERE product_id = ? AND user_id = ?", (product_id, user_id)
        )
        return

    product = await app.repo.get_product(product_id)
    if not product or not product["is_active"]:
        raise RestockError("Товар недоступен.")
    if product["stock_available"]:
        raise RestockError("Товар уже в наличии. Откройте карточку заново.")
    await db.execute(
        "INSERT INTO restock_subscriptions (product_id, user_id) SELECT id, ? FROM products"
        " WHERE id = ? AND is_active = 1 ON CONFLICT(product_id, user_id) DO NOTHING",
        (user_id, product_id),
    )


async def send_restock(app) -> None:
    db = app.repo.db
    now = now_ts()
    rows = await db.fetchall(
        "SELECT s.product_id, s.user_id, p.title FROM restock_subscriptions s"
        " JOIN products p ON p.id = s.product_id JOIN users u ON u.tg_id = s.user_id"
        " WHERE p.is_active = 1 AND u.is_banned = 0 AND s.next_attempt <= ?"
        " AND EXISTS (SELECT 1 FROM stock_items i WHERE i.product_id = p.id AND i.status = 'available')"
        " ORDER BY s.next_attempt, s.product_id, s.user_id LIMIT 40", (now,)
    )
    for row in rows:
        key = (row["product_id"], row["user_id"])
        claimed = await db.execute(
            "UPDATE restock_subscriptions SET next_attempt = ? WHERE product_id = ? AND user_id = ? AND next_attempt <= ?",
            (now + 300, *key, now),
        )
        if not claimed:
            continue
        if app.config.mini_app_url:
            button = btn("Открыть витрину", web_app=app.config.mini_app_url)
        else:
            button = btn("Открыть товар", f"p:open:{row['product_id']}")
        try:
            await app.api.send_message(
                row["user_id"], f"📦 <b>{h(row['title'])}</b> снова в наличии.", keyboard=Keyboard().row(button)
            )
        except TelegramError as error:
            if error.code not in (400, 403):
                log.warning("Уведомление о поступлении будет повторено: %s", error)
                continue
        await db.execute(
            "DELETE FROM restock_subscriptions WHERE product_id = ? AND user_id = ? AND next_attempt = ?",
            (*key, now + 300),
        )


async def restock_loop(app) -> None:
    while True:
        try:
            if not app.settings.get_bool("maintenance"):
                await send_restock(app)
        except Exception:
            log.exception("Ошибка проверки подписок на поступление")
        await asyncio.sleep(30)
