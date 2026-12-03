"""Мониторинг платежей: ожидающие счета и принудительная проверка."""
from __future__ import annotations

from app.core.filters import Callback, CallbackExact
from app.core.keyboards import Keyboard, btn
from app.core.router import Router
from app.handlers.admin.common import admin_log
from app.utils import fmt_dt_short, fmt_money, h, now_ts

router = Router("admin-payments")


async def payments_screen(ctx) -> tuple[str, Keyboard]:
    pending = await ctx.repo.pending_orders(limit=15)
    keyboard = Keyboard()
    total = sum(int(order["total_kop"]) for order in pending)
    lines = [
        "💳 <b>Платежи</b>",
        "",
        f"⏳ Ожидают оплаты: <b>{len(pending)}</b> на {fmt_money(total)}",
        f"🧪 Демо-режим: {'включён' if ctx.payments.mock else 'выключен'}",
        "",
    ]
    if not pending:
        lines.append("Ожидающих счетов нет.")
    for order in pending:
        title = order.get("product_title") or ("Пополнение" if order["kind"] == "topup" else "Товар")
        ttl = ""
        if order.get("expires_at"):
            left = int(order["expires_at"]) - now_ts()
            ttl = f" · {max(0, left // 60)} мин"
        lines.append(
            f"• #{order['id']} · {h(title)} · {fmt_money(int(order['total_kop']))} · "
            f"{h(str(order.get('method') or '—'))}{ttl}"
        )
        keyboard.row(
            btn(f"🔄 #{order['id']} · {fmt_money(int(order['total_kop']))}", f"ad:payments:{order['id']}")
        )
    keyboard.row(btn("🔄 Проверить все", "ad:payments:check"))
    keyboard.row(btn("⬅️ Назад", "ad:panel"))
    return "\n".join(lines), keyboard


@router.callback(CallbackExact("ad:payments"))
async def cb_payments(ctx) -> None:
    await ctx.answer()
    text, keyboard = await payments_screen(ctx)
    await ctx.show(text, keyboard)


@router.callback(Callback("ad:payments:"))
async def cb_payments_action(ctx) -> None:
    parts = (ctx.callback.data or "").split(":")
    action = parts[2] if len(parts) > 2 else ""

    if action == "check":
        await ctx.answer("Проверяю все счета…")
        orders = await ctx.repo.orders_to_check(limit=100)
        paid = 0
        for order in orders:
            before = order["status"]
            status = await ctx.payments.check_order(order)
            if status == "paid" and before != "delivered":
                paid += 1
        await admin_log(ctx, "check_payments", f"checked={len(orders)} paid={paid}")
        await ctx.notify(f"🔄 Проверено счетов: {len(orders)}. Новых оплат: {paid}.")
        text, keyboard = await payments_screen(ctx)
        await ctx.show(text, keyboard)
        return

    if action.isdigit():
        order = await ctx.repo.get_order(int(action))
        if not order:
            await ctx.answer("Заказ не найден", alert=True)
            return
        await ctx.answer("Проверяю…")
        status = await ctx.payments.check_order(order)
        fresh = await ctx.repo.get_order(int(action)) or order
        await ctx.notify(
            f"Заказ #{order['id']}: провайдер вернул <b>{h(status)}</b>, "
            f"в базе <b>{h(fresh['status'])}</b> · {fmt_dt_short(now_ts())}"
        )
        text, keyboard = await payments_screen(ctx)
        await ctx.show(text, keyboard)
        return

    await ctx.answer("Неизвестное действие", alert=True)
