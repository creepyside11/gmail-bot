"""Выдача товара и финализация оплаченных заказов."""
from __future__ import annotations

import logging
from typing import Any

from app.core.keyboards import Keyboard, btn
from app.services.notify import notify_admins, notify_user
from app.utils import fmt_money, h, plural

log = logging.getLogger(__name__)

METHOD_TITLES = {
    "crypto": "Криптовалюта",
    "sbp": "СБП",
    "card": "Банковская карта",
    "balance": "Баланс",
    "mock": "Демо-оплата",
}


def method_label(code: str | None) -> str:
    return METHOD_TITLES.get(code or "", code or "—")


def credentials_block(credentials: str) -> str:
    return f"<pre>{h(credentials)}</pre>"


def delivery_text(order: dict, credentials: str) -> str:
    emoji = order.get("product_emoji") or "📦"
    title = order.get("product_title") or "Товар"
    qty = int(order.get("qty") or 1)
    lines = [
        f"✅ <b>Заказ #{order['id']} оплачен</b>",
        "",
        f"{emoji} {h(title)} × {qty}",
        f"💵 {fmt_money(int(order.get('total_kop') or 0))} · {method_label(order.get('method'))}",
        "",
        f"🔑 Ваши данные — логин:пароль ({qty} {plural(qty, 'аккаунт', 'аккаунта', 'аккаунтов')}):",
        credentials_block(credentials),
        "",
        "Нажмите на блок с данными, чтобы скопировать.",
    ]
    return "\n".join(lines)


def purchase_keyboard() -> Keyboard:
    keyboard = Keyboard()
    keyboard.row(btn("🛒 Купить ещё", "m:shop"), btn("📦 Мои заказы", "m:orders"))
    keyboard.row(btn("👤 Профиль", "m:profile"))
    return keyboard


async def deliver_order(app: Any, order: dict) -> tuple[bool, str]:
    """Помечает позиции склада проданными и сохраняет их в заказе."""
    repo = app.repo
    order_id = int(order["id"])
    qty = int(order["qty"] or 1)

    await repo.mark_order_stock_sold(order_id)
    items = await repo.order_stock_items(order_id)

    if len(items) < qty and order.get("product_id"):
        need = qty - len(items)
        reserved = await repo.reserve_stock(int(order["product_id"]), need, order_id, 120)
        if reserved:
            await repo.mark_order_stock_sold(order_id)
            items = await repo.order_stock_items(order_id)

    if not items:
        await repo.set_order_status(order_id, "paid", note="оплачен, товара нет на складе")
        await notify_admins(
            app,
            f"❗ <b>Оплата без товара</b>\n"
            f"Заказ #{order_id} · {order.get('product_title') or '—'} × {qty}\n"
            f"Пользователь: <code>{order['user_id']}</code>\n"
            f"На складе нет аккаунтов — нужна ручная выдача или возврат.",
            force=True,
        )
        return False, ""

    credentials = "\n".join(item["credentials"] for item in items)
    await repo.mark_delivered(order_id, credentials)
    await repo.add_spent(int(order["user_id"]), int(order["total_kop"] or 0))

    if len(items) < qty:
        await notify_admins(
            app,
            f"⚠️ <b>Частичная выдача</b>\nЗаказ #{order_id}: выдано {len(items)} из {qty}.",
            force=True,
        )
    return True, credentials


async def finalize_payment(app: Any, order: dict) -> bool:
    """Идемпотентно проводит оплату: баланс/выдача/уведомления/реферал."""
    repo = app.repo
    order_id = int(order["id"])
    if not await repo.mark_paid(order_id):
        return False

    fresh = await repo.get_order(order_id) or order
    total = int(fresh.get("total_kop") or 0)
    user_id = int(fresh["user_id"])
    user = await repo.get_user(user_id)
    username = (user or {}).get("username")

    if fresh.get("kind") == "topup":
        balance = await repo.adjust_balance(user_id, total)
        await notify_user(
            app,
            user_id,
            f"✅ <b>Баланс пополнен</b> на {fmt_money(total)}\n"
            f"💰 Текущий баланс: <b>{fmt_money(balance)}</b>",
            Keyboard().row(btn("🛒 В магазин", "m:shop"), btn("👤 Профиль", "m:profile")),
        )
        await notify_admins(
            app,
            f"💳 <b>Пополнение баланса</b>\n"
            f"👤 <code>{user_id}</code> {('@' + username) if username else ''}\n"
            f"💵 {fmt_money(total)} · {method_label(fresh.get('method'))}",
        )
        return True

    delivered, credentials = await deliver_order(app, fresh)
    if delivered:
        await notify_user(
            app, user_id, delivery_text(fresh, credentials), purchase_keyboard()
        )
        if fresh.get("promo_id"):
            await repo.use_promo(int(fresh["promo_id"]), user_id, order_id)
        await _pay_referral(app, fresh, user)
    else:
        await notify_user(
            app,
            user_id,
            f"✅ Оплата заказа #{order_id} получена, но товар закончился.\n"
            "Администратор уже уведомлён и свяжется с вами в ближайшее время.",
        )

    await notify_admins(
        app,
        f"💰 <b>Новая продажа</b> #{order_id}\n"
        f"📦 {h(fresh.get('product_title') or '—')} × {fresh.get('qty')}\n"
        f"💵 {fmt_money(total)} · {method_label(fresh.get('method'))}\n"
        f"👤 <code>{user_id}</code> {('@' + username) if username else ''}",
    )
    return True


async def _pay_referral(app: Any, order: dict, user: dict | None) -> None:
    referrer_id = (user or {}).get("referrer_id")
    if not referrer_id:
        return
    percent = app.settings.get_int("referral_percent", 10)
    if percent <= 0:
        return
    total = int(order.get("total_kop") or 0)
    bonus = total * percent // 100
    if bonus <= 0:
        return
    try:
        await app.repo.adjust_balance(int(referrer_id), bonus)
        await app.repo.add_ref_earned(int(referrer_id), bonus)
        await notify_user(
            app,
            int(referrer_id),
            f"🎁 <b>Реферальное начисление</b>\n"
            f"Ваш реферал купил на {fmt_money(total)} — вам зачислено {fmt_money(bonus)}.",
        )
    except Exception:
        log.exception("Не удалось начислить реферальный бонус")
