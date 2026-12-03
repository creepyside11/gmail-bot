"""Управление заказами."""
from __future__ import annotations

from app.core.filters import AnyContent, Callback, CallbackExact
from app.core.keyboards import Keyboard, btn
from app.core.router import Router
from app.handlers.admin.common import admin_log
from app.services.notify import notify_user
from app.services.orders import credentials_block, method_label
from app.utils import fmt_dt, fmt_money, h

router = Router("admin-orders")

PAGE_SIZE = 8
STATUS_FILTERS = [
    ("pending", "⏳ Ожидают"),
    ("paid", "✅ Оплаченные"),
    ("canceled", "❌ Отменённые"),
    ("all", "📋 Все"),
]
STATUS_NAMES = {
    "pending": "⏳ Ожидает оплаты",
    "paid": "✅ Оплачен",
    "delivered": "✅ Выдан",
    "canceled": "❌ Отменён",
    "expired": "⌛ Истёк",
    "refunded": "↩️ Возврат",
    "failed": "⚠️ Ошибка",
}


def status_name(status: str) -> str:
    return STATUS_NAMES.get(status, status)


async def orders_menu(ctx) -> tuple[str, Keyboard]:
    stats = await ctx.repo.orders_stats()
    keyboard = Keyboard()
    for code, title in STATUS_FILTERS:
        count = {
            "pending": int(stats.get("pending") or 0),
            "paid": int(stats.get("paid") or 0),
            "canceled": int(stats.get("canceled") or 0),
            "all": int(stats.get("total") or 0),
        }[code]
        keyboard.row(btn(f"{title} · {count}", f"ad:orders:{code}:0"))
    keyboard.row(btn("🔍 Поиск по ID", "ad:orders:find"))
    keyboard.row(btn("📤 Экспорт CSV", "ad:export:orders"))
    keyboard.row(btn("⬅️ Назад", "ad:panel"))
    text = (
        "🧾 <b>Заказы</b>\n\n"
        f"Всего: <b>{int(stats.get('total') or 0)}</b> · "
        f"оплачено {int(stats.get('paid') or 0)} · "
        f"ждут {int(stats.get('pending') or 0)}\n"
        f"Выручка: <b>{fmt_money(int(stats.get('revenue') or 0))}</b>"
    )
    return text, keyboard


async def orders_page(ctx, status: str, page: int) -> tuple[str, Keyboard]:
    query_status = None if status == "all" else status
    total = await ctx.repo.count_orders(query_status)
    pages = max(1, (total + PAGE_SIZE - 1) // PAGE_SIZE)
    page = max(0, min(page, pages - 1))
    rows = await ctx.repo.list_orders(
        status=query_status, limit=PAGE_SIZE, offset=page * PAGE_SIZE
    )
    keyboard = Keyboard()
    for order in rows:
        emoji = STATUS_NAMES.get(order["status"], "•").split(" ")[0]
        title = order.get("product_title") or ("Пополнение" if order["kind"] == "topup" else "Товар")
        keyboard.row(
            btn(
                f"{emoji} #{order['id']} · {title} · {fmt_money(int(order['total_kop']))}",
                f"ad:order:{order['id']}",
            )
        )
    if pages > 1:
        nav: list = []
        if page > 0:
            nav.append(btn("◀️", f"ad:orders:{status}:{page - 1}"))
        nav.append(btn(f"{page + 1}/{pages}", "noop"))
        if page < pages - 1:
            nav.append(btn("▶️", f"ad:orders:{status}:{page + 1}"))
        keyboard.row(*nav)
    keyboard.row(btn("⬅️ К фильтрам", "ad:orders"), btn("🏠 Панель", "ad:panel"))
    label = dict(STATUS_FILTERS).get(status, status)
    return f"🧾 <b>Заказы</b> · {label}\nНайдено: <b>{total}</b>\n\nВыберите заказ 👇", keyboard


async def order_card(ctx, order_id: int) -> tuple[str, Keyboard] | None:
    order = await ctx.repo.get_order(order_id)
    if not order:
        return None
    keyboard = Keyboard()
    status = str(order["status"])
    keyboard.row(btn("👤 Пользователь", f"ad:user:{order['user_id']}"))
    if status == "pending":
        keyboard.row(btn("🔄 Проверить оплату", f"ad:order:{order_id}:check"))
        keyboard.row(btn("❌ Отменить", f"ad:order:{order_id}:cancel"))
    if status in ("paid", "delivered"):
        keyboard.row(btn("📤 Отправить данные", f"ad:order:{order_id}:resend"))
    if status == "paid" and not order.get("credentials"):
        keyboard.row(btn("📦 Выдать вручную", f"ad:order:{order_id}:deliver"))
        if order.get("provider") in ("sbp", "card"):
            keyboard.row(btn("↩️ Вернуть деньги", f"ad:order:{order_id}:refund"))
    keyboard.row(btn("⬅️ К заказам", "ad:orders"), btn("🏠 Панель", "ad:panel"))

    lines = [
        f"🧾 <b>Заказ #{order['id']}</b>",
        f"👤 <code>{order['user_id']}</code> {('@' + h(order['user_username'])) if order.get('user_username') else ''}",
        f"📅 {fmt_dt(order.get('created_at'))}",
        "",
    ]
    if order.get("kind") == "topup":
        lines.append(f"💳 <b>Пополнение баланса</b> · {fmt_money(int(order['total_kop']))}")
    else:
        lines += [
            f"{order.get('product_emoji') or '📦'} {h(order.get('product_title') or 'Товар')} × {order['qty']}",
            f"💵 {fmt_money(int(order['total_kop']))} · {method_label(order.get('method'))}",
        ]
        if int(order.get("discount_kop") or 0):
            lines.append(f"🎟 Скидка: −{fmt_money(int(order['discount_kop']))} (промокод {h(order.get('promo_code') or '')})")
    lines.append(f"📌 Статус: {status_name(status)}")
    if order.get("paid_at"):
        lines.append(f"✅ Оплачен: {fmt_dt(order['paid_at'])}")
    if order.get("delivered_at"):
        lines.append(f"📦 Выдан: {fmt_dt(order['delivered_at'])}")
    if order.get("external_id"):
        lines.append(f"🔗 Платёж: <code>{h(order['external_id'])}</code>")
    if order.get("note"):
        lines.append(f"📝 Примечание: {h(order['note'])}")
    if order.get("credentials"):
        lines += ["", "🔑 <b>Выданные данные:</b>", credentials_block(order["credentials"])]
    return "\n".join(lines), keyboard


@router.callback(CallbackExact("ad:orders"))
async def cb_orders(ctx) -> None:
    await ctx.answer()
    text, keyboard = await orders_menu(ctx)
    await ctx.show(text, keyboard)


@router.callback(Callback("ad:orders:"))
async def cb_orders_list(ctx) -> None:
    parts = (ctx.callback.data or "").split(":")
    if len(parts) < 3:
        await ctx.answer("Некорректный запрос", alert=True)
        return
    if parts[2] == "find":
        await ctx.answer()
        await ctx.fsm.set("admin:orders:find")
        await ctx.show(
            "🔍 <b>Поиск заказа</b>\n\nОтправьте номер заказа или Telegram ID пользователя.",
            Keyboard().row(btn("❌ Отмена", "ad:orders")),
        )
        return
    status = parts[2]
    page = int(parts[3]) if len(parts) > 3 and parts[3].isdigit() else 0
    if status not in {code for code, _ in STATUS_FILTERS}:
        await ctx.answer("Неизвестный фильтр", alert=True)
        return
    await ctx.answer()
    text, keyboard = await orders_page(ctx, status, page)
    await ctx.show(text, keyboard)


@router.message(AnyContent(), state="admin:orders:find")
async def orders_find(ctx) -> None:
    query = (ctx.text or "").strip().lstrip("#")
    await ctx.fsm.clear()
    if not query.isdigit():
        await ctx.reply("Введите число — номер заказа или Telegram ID.")
        return
    rows = await ctx.repo.list_orders(search=query, limit=10, offset=0)
    keyboard = Keyboard()
    lines = [f"🔍 <b>Результаты поиска:</b> {h(query)}", ""]
    if not rows:
        lines.append("Ничего не найдено.")
    for order in rows:
        title = order.get("product_title") or ("Пополнение" if order["kind"] == "topup" else "Товар")
        lines.append(
            f"#{order['id']} · {h(title)} · {fmt_money(int(order['total_kop']))} · "
            f"{status_name(order['status'])} · <code>{order['user_id']}</code>"
        )
        keyboard.row(btn(f"#{order['id']} · {title}", f"ad:order:{order['id']}"))
    keyboard.row(btn("⬅️ К заказам", "ad:orders"), btn("🏠 Панель", "ad:panel"))
    await ctx.reply("\n".join(lines), keyboard)


@router.callback(Callback("ad:order:"))
async def cb_order_action(ctx) -> None:
    parts = (ctx.callback.data or "").split(":")
    if len(parts) < 3 or not parts[2].isdigit():
        await ctx.answer("Некорректный запрос", alert=True)
        return
    order_id = int(parts[2])
    action = parts[3] if len(parts) > 3 else ""
    order = await ctx.repo.get_order(order_id)
    if not order:
        await ctx.answer("Заказ не найден", alert=True)
        return

    if not action:
        await ctx.answer()
        card = await order_card(ctx, order_id)
        if card:
            await ctx.show(*card)
        return

    if action == "check":
        await ctx.answer("Проверяю…")
        await ctx.payments.check_order(order)
        order = await ctx.repo.get_order(order_id) or order
        card = await order_card(ctx, order_id)
        if card:
            await ctx.show(*card)
        await ctx.notify(f"🔄 Статус заказа #{order_id}: {status_name(order['status'])}")
        return

    if action == "resend":
        credentials = order.get("credentials")
        if not credentials:
            await ctx.answer("Данных нет — заказ не выдан", alert=True)
            return
        title = h(order.get("product_title") or "Товар")
        sent = await notify_user(
            ctx.app,
            int(order["user_id"]),
            f"🔑 <b>Заказ #{order_id}</b> · {title} × {order['qty']}\n\n{credentials_block(credentials)}",
        )
        await ctx.answer("Отправлено" if sent else "Пользователь заблокировал бота", alert=not sent)
        await admin_log(ctx, "resend_order", f"#{order_id}")
        return

    if action == "cancel":
        if order["status"] != "pending":
            await ctx.answer("Заказ уже не в статусе ожидания", alert=True)
            return
        await ctx.repo.set_order_status(order_id, "canceled", "отменён администратором")
        await ctx.repo.release_order_stock(order_id)
        await admin_log(ctx, "cancel_order", f"#{order_id}")
        await ctx.answer("Заказ отменён")
        card = await order_card(ctx, order_id)
        if card:
            await ctx.show(*card)
        return

    if action == "deliver":
        from app.services.orders import deliver_order, delivery_text

        await ctx.answer("Выдаю…")
        ok, credentials = await deliver_order(ctx.app, order)
        fresh = await ctx.repo.get_order(order_id) or order
        if ok:
            await notify_user(ctx.app, int(fresh["user_id"]), delivery_text(fresh, credentials))
            await ctx.notify(f"✅ Заказ #{order_id} выдан вручную ({len(credentials.splitlines())} шт.)")
            await admin_log(ctx, "manual_deliver", f"#{order_id}")
        else:
            await ctx.notify(f"❌ Выдать заказ #{order_id} не удалось: на складе нет аккаунтов")
        card = await order_card(ctx, order_id)
        if card:
            await ctx.show(*card)
        return

    if action == "refund":
        provider = ctx.payments.providers.get(str(order.get("method") or ""))
        if provider is None or not order.get("external_id"):
            await ctx.answer("Возврат недоступен для этого платежа", alert=True)
            return
        await ctx.answer("Отправляю возврат…")
        ok, message = await provider.refund(str(order["external_id"]))
        if ok:
            await ctx.repo.set_order_status(order_id, "refunded", f"возврат: {message}")
            await notify_user(
                ctx.app,
                int(order["user_id"]),
                f"↩️ По заказу #{order_id} оформлен возврат.\n"
                f"Средства вернутся на счёт в течение 1–3 рабочих дней.",
            )
            await admin_log(ctx, "refund_order", f"#{order_id} {message}")
            await ctx.notify(f"✅ Возврат по заказу #{order_id} принят: {message}")
        else:
            await ctx.notify(f"❌ Возврат по заказу #{order_id} не удался: {message}")
        card = await order_card(ctx, order_id)
        if card:
            await ctx.show(*card)
        return

    await ctx.answer("Неизвестное действие", alert=True)
