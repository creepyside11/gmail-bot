"""Оформление заказа и оплата."""
from __future__ import annotations

import logging

from app.core.filters import Callback
from app.core.keyboards import Keyboard, btn
from app.core.router import Router
from app.handlers.user.shop import product_card
from app.services.orders import finalize_payment, method_label
from app.services.payments.base import PaymentError
from app.utils import fmt_money, h, now_ts

log = logging.getLogger(__name__)
router = Router("user-checkout")

MAX_PENDING_ORDERS = 3


async def _promo_for(ctx, subtotal: int) -> tuple[dict | None, int]:
    """Проверяет личный промокод с учётом суммы текущего заказа."""
    if ctx.chat_id != ctx.user_id or not ctx.settings.get_bool("promo_enabled", True):
        return None, 0
    code = await ctx.repo.selected_promo(ctx.user_id)
    if not code:
        return None, 0
    promo, error = await ctx.repo.validate_promo(str(code), ctx.user_id, subtotal)
    if error:
        return None, 0
    return promo, ctx.repo.promo_discount(promo, subtotal)


async def payment_methods_screen(ctx, product: dict, qty: int) -> tuple[str, Keyboard]:
    price = int(product["price_kop"])
    subtotal = price * qty
    promo, discount = await _promo_for(ctx, subtotal)
    total = max(0, subtotal - discount)
    balance = int((ctx.user or {}).get("balance_kop") or 0)

    keyboard = Keyboard()
    for method in ctx.payments.available_methods():
        keyboard.row(btn(f"{method['emoji']} {method['title']}", f"pay:{product['id']}:{method['code']}"))
    if ctx.payments.balance_enabled():
        keyboard.row(btn(f"💰 Баланс · {fmt_money(balance)}", f"pay:{product['id']}:balance"))
    keyboard.row(btn("🎟 Промокод", "promo:enter"), btn("⬅️ Назад", f"p:open:{product['id']}"))

    lines = [
        f"{product['emoji']} <b>{h(product['title'])}</b> × {qty}",
        "",
        f"💵 Сумма: {fmt_money(subtotal)}",
    ]
    if promo and discount:
        lines.append(
            f"🎟 Скидка по промокоду: −{fmt_money(discount)}"
        )
    lines += [
        f"💰 <b>К оплате: {fmt_money(total)}</b>",
        "",
        "Выберите способ оплаты 👇",
    ]
    if total == 0:
        lines.append("🎁 Промокод покрывает всю сумму — заказ будет выдан сразу.")
    return "\n".join(lines), keyboard


def payment_screen(ctx, order: dict, pay_url: str | None, mock: bool) -> tuple[str, Keyboard]:
    total = int(order["total_kop"])
    ttl = max(1, int((order.get("expires_at") or now_ts()) - now_ts()) // 60)
    keyboard = Keyboard()
    if pay_url:
        keyboard.row(btn("💳 Перейти к оплате", url=pay_url))
    if mock:
        keyboard.row(btn("🧪 Подтвердить демо-оплату", f"ord:mock:{order['id']}"))
    keyboard.row(btn("✅ Я оплатил · проверить", f"ord:check:{order['id']}"))
    keyboard.row(btn("❌ Отменить заказ", f"ord:cancel:{order['id']}"))
    keyboard.row(btn("⬅️ В меню", "m:main"))

    title = order.get("product_title") or "Товар"
    lines = [
        f"🧾 <b>Заказ #{order['id']}</b>",
        "",
        f"{order.get('product_emoji') or '📦'} {h(title)} × {order['qty']}",
        f"💰 К оплате: <b>{fmt_money(total)}</b>",
        f"💳 Способ: {method_label(order.get('method'))}",
    ]
    if order.get("discount_kop"):
        lines.append(f"🎟 Скидка по промокоду: −{fmt_money(int(order['discount_kop']))}")
    lines += ["", f"⏳ Счёт действует ещё ~{ttl} мин.", ""]
    if mock:
        lines.append("🧪 <b>Демо-режим:</b> реальная оплата не требуется — нажмите кнопку подтверждения.")
    elif pay_url:
        lines.append("Нажмите «Перейти к оплате». Аккаунты придут автоматически сразу после оплаты.")
    else:
        lines.append("Ссылка на оплату недоступна. Напишите в поддержку.")
    return "\n".join(lines), keyboard


async def _cancel_extra_pending(ctx) -> None:
    pending = await ctx.repo.user_pending_orders(ctx.user_id)
    if len(pending) < MAX_PENDING_ORDERS:
        return
    for order in pending[: len(pending) - MAX_PENDING_ORDERS + 1]:
        await ctx.repo.set_order_status(int(order["id"]), "canceled", "заменён новым заказом")
        await ctx.repo.release_order_stock(int(order["id"]))


async def create_purchase_order(ctx, product: dict, qty: int, method: str) -> tuple[dict | None, str | None]:
    repo = ctx.repo
    subtotal = int(product["price_kop"]) * qty
    promo, discount = await _promo_for(ctx, subtotal)
    total = max(0, subtotal - discount)
    ttl_minutes = max(5, ctx.settings.get_int("order_ttl_minutes", 20))
    expires_at = now_ts() + ttl_minutes * 60

    if method == "balance" and int((ctx.user or {}).get("balance_kop") or 0) < total:
        return None, "Недостаточно средств на балансе"

    await _cancel_extra_pending(ctx)

    async with repo.db.transaction():
        order = await repo.create_order(
            ctx.user_id,
            product_id=int(product["id"]),
            qty=qty,
            unit_price_kop=int(product["price_kop"]),
            subtotal_kop=subtotal,
            discount_kop=discount,
            total_kop=total,
            promo_id=int(promo["id"]) if promo else None,
            promo_code=str(promo["code"]) if promo else None,
            method=method,
            expires_at=expires_at,
        )
        if not order:
            return None, "Не удалось создать заказ"

        reserved = await repo.reserve_stock(int(product["id"]), qty, int(order["id"]), ttl_minutes * 60)
        if not reserved:
            await repo.set_order_status(int(order["id"]), "canceled", "нет товара на складе")
            return None, "Аккаунты только что закончились. Попробуйте меньшее количество."

        if method == "balance":
            if not await repo.debit_balance(ctx.user_id, total):
                await repo.set_order_status(int(order["id"]), "canceled", "недостаточно средств на балансе")
                await repo.release_order_stock(int(order["id"]))
                return None, "Недостаточно средств на балансе"
            await repo.set_order_payment(
                int(order["id"]), method="balance", provider="balance", external_id=None, pay_url=None
            )

    if method == "balance":
        await finalize_payment(ctx.app, order)
        return await repo.get_order(int(order["id"])), None

    if total == 0:
        await repo.set_order_payment(
            int(order["id"]), method="promo", provider="promo", external_id=None, pay_url=None
        )
        await finalize_payment(ctx.app, order)
        return await repo.get_order(int(order["id"])), None

    try:
        await ctx.payments.create_for_order(order, ctx.user)
    except PaymentError as error:
        log.warning("Не удалось выставить счёт по заказу %s: %s", order["id"], error)
        await repo.set_order_status(int(order["id"]), "canceled", f"ошибка платежа: {error.message}")
        await repo.release_order_stock(int(order["id"]))
        return None, "Платёжная система недоступна. Попробуйте другой способ или позже."
    return await repo.get_order(int(order["id"])), None


@router.callback(Callback("buy:"))
async def cb_buy(ctx) -> None:
    parts = (ctx.callback.data or "").split(":")
    if len(parts) < 2 or not parts[1].isdigit():
        await ctx.answer("Товар не найден", alert=True)
        return
    product = await ctx.repo.get_product(int(parts[1]))
    if not product or not product.get("is_active"):
        await ctx.answer("Товар недоступен", alert=True)
        return
    qty = int(await ctx.fsm.get_value("qty", 1) or 1)
    stock = int(product.get("stock_available") or 0)
    if stock <= 0:
        await ctx.answer("Товара нет в наличии", alert=True)
        return
    qty = max(1, min(qty, stock))
    if not ctx.payments.available_methods() and not ctx.payments.balance_enabled():
        await ctx.answer("Оплата временно недоступна, напишите в поддержку", alert=True)
        return
    await ctx.fsm.update(product_id=int(product["id"]), qty=qty)
    await ctx.answer()
    text, keyboard = await payment_methods_screen(ctx, product, qty)
    await ctx.show(text, keyboard)


@router.callback(Callback("pay:"))
async def cb_pay(ctx) -> None:
    parts = (ctx.callback.data or "").split(":")
    if len(parts) < 3 or not parts[1].isdigit():
        await ctx.answer("Некорректный запрос", alert=True)
        return
    product = await ctx.repo.get_product(int(parts[1]))
    if not product or not product.get("is_active"):
        await ctx.answer("Товар недоступен", alert=True)
        return
    method = parts[2]
    if method == "balance" and not ctx.payments.balance_enabled():
        await ctx.answer("Оплата с баланса отключена", alert=True)
        return
    if method != "balance" and method not in {m["code"] for m in ctx.payments.available_methods()}:
        await ctx.answer("Способ оплаты недоступен", alert=True)
        return

    qty = int(await ctx.fsm.get_value("qty", 1) or 1)
    await ctx.answer("Создаю заказ…")
    order, error = await create_purchase_order(ctx, product, qty, method)
    if error or not order:
        await ctx.answer(error or "Ошибка создания заказа", alert=True)
        text, keyboard = await product_card(ctx, product, qty)
        await ctx.show(text, keyboard)
        return

    if order["status"] in ("paid", "delivered"):
        from app.handlers.user.orders import show_order_card

        await ctx.fsm.clear()
        await show_order_card(ctx, int(order["id"]))
        return

    text, keyboard = payment_screen(
        ctx, order, order.get("pay_url"), mock=bool(ctx.payments.mock)
    )
    await ctx.show(text, keyboard)


@router.callback(Callback("ord:check:"))
async def cb_order_check(ctx) -> None:
    parts = (ctx.callback.data or "").split(":")
    if len(parts) < 3 or not parts[2].isdigit():
        await ctx.answer("Заказ не найден", alert=True)
        return
    order = await ctx.repo.get_order(int(parts[2]))
    if not order or int(order["user_id"]) != ctx.user_id:
        await ctx.answer("Заказ не найден", alert=True)
        return

    if order["status"] in ("pending", "canceled", "expired"):
        await ctx.payments.check_order(order)
        order = await ctx.repo.get_order(int(order["id"])) or order

    from app.handlers.user.orders import show_order_card

    if order["status"] in ("paid", "delivered"):
        await ctx.answer("Оплата получена ✅")
        await ctx.fsm.clear()
        await show_order_card(ctx, int(order["id"]))
        return

    await ctx.answer("Оплата ещё не поступила. Если вы только что оплатили — подождите 10–20 секунд.", alert=True)
    text, keyboard = payment_screen(
        ctx, order, order.get("pay_url"), mock=bool(ctx.payments.mock)
    )
    await ctx.show(text, keyboard)


@router.callback(Callback("ord:cancel:"))
async def cb_order_cancel(ctx) -> None:
    parts = (ctx.callback.data or "").split(":")
    if len(parts) < 3 or not parts[2].isdigit():
        await ctx.answer("Заказ не найден", alert=True)
        return
    order = await ctx.repo.get_order(int(parts[2]))
    if not order or int(order["user_id"]) != ctx.user_id:
        await ctx.answer("Заказ не найден", alert=True)
        return
    if order["status"] != "pending":
        await ctx.answer("Заказ уже нельзя отменить", alert=True)
        return
    await ctx.repo.set_order_status(int(order["id"]), "canceled", "отменён пользователем")
    await ctx.repo.release_order_stock(int(order["id"]))
    await ctx.answer("Заказ отменён")
    keyboard = Keyboard().row(btn("🛒 В магазин", "m:shop"), btn("⬅️ В меню", "m:main"))
    await ctx.show(
        f"❌ Заказ #{order['id']} отменён.\n\nАккаунты вернулись на склад, деньги не списаны.",
        keyboard,
    )


@router.callback(Callback("ord:mock:"))
async def cb_mock_confirm(ctx) -> None:
    parts = (ctx.callback.data or "").split(":")
    if len(parts) < 3 or not parts[2].isdigit():
        await ctx.answer("Заказ не найден", alert=True)
        return
    if not ctx.payments.mock:
        await ctx.answer("Демо-режим выключен", alert=True)
        return
    order = await ctx.repo.get_order(int(parts[2]))
    if not order or int(order["user_id"]) != ctx.user_id:
        await ctx.answer("Заказ не найден", alert=True)
        return
    await ctx.payments.confirm_manual(order)
    order = await ctx.repo.get_order(int(order["id"])) or order
    await ctx.answer("Демо-оплата подтверждена ✅")
    from app.handlers.user.orders import show_order_card

    await ctx.fsm.clear()
    await show_order_card(ctx, int(order["id"]))
