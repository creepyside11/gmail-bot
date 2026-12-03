"""История заказов и повторная выдача данных."""
from __future__ import annotations

from app.core.filters import Callback, Command
from app.core.keyboards import Keyboard, btn
from app.core.router import Router
from app.services.orders import credentials_block, method_label
from app.utils import fmt_dt, fmt_money, h

router = Router("user-orders")

STATUS_LABELS = {
    "pending": ("⏳", "Ожидает оплаты"),
    "paid": ("✅", "Оплачен"),
    "delivered": ("✅", "Выдан"),
    "canceled": ("❌", "Отменён"),
    "expired": ("⌛", "Истёк"),
    "refunded": ("↩️", "Возврат"),
    "failed": ("⚠️", "Ошибка"),
}
PAGE_SIZE = 6


def status_label(status: str) -> str:
    emoji, title = STATUS_LABELS.get(status, ("•", status))
    return f"{emoji} {title}"


def order_card(order: dict) -> tuple[str, Keyboard]:
    status = str(order.get("status") or "")
    keyboard = Keyboard()

    if order.get("kind") == "topup":
        lines = [
            f"🧾 <b>Пополнение #{order['id']}</b>",
            f"📅 {fmt_dt(order.get('created_at'))}",
            f"💵 Сумма: <b>{fmt_money(int(order['total_kop']))}</b>",
            f"💳 Способ: {method_label(order.get('method'))}",
            f"Статус: {'✅ Зачислено' if status == 'paid' else status_label(status)}",
        ]
        if status == "pending":
            if order.get("pay_url"):
                keyboard.row(btn("💳 Перейти к оплате", url=order["pay_url"]))
            keyboard.row(btn("✅ Проверить оплату", f"ord:check:{order['id']}"))
            keyboard.row(btn("❌ Отменить", f"ord:cancel:{order['id']}"))
        keyboard.row(btn("⬅️ В меню", "m:main"))
        return "\n".join(lines), keyboard

    title = order.get("product_title") or "Товар"
    lines = [
        f"🧾 <b>Заказ #{order['id']}</b>",
        f"📅 {fmt_dt(order.get('created_at'))}",
        "",
        f"{order.get('product_emoji') or '📦'} {h(title)} × {order.get('qty')}",
        f"💵 {fmt_money(int(order.get('total_kop') or 0))} · {method_label(order.get('method'))}",
    ]
    if int(order.get("discount_kop") or 0):
        lines.append(f"🎟 Скидка: −{fmt_money(int(order['discount_kop']))}")
    lines.append(f"Статус: {status_label(status)}")

    credentials = order.get("credentials")
    if status == "delivered" and credentials:
        lines += ["", "🔑 <b>Данные аккаунтов:</b>", credentials_block(credentials)]
        keyboard.row(btn("📋 Отправить данные ещё раз", f"ord:creds:{order['id']}"))
        keyboard.row(btn("🛒 Купить ещё", "m:shop"))
    elif status == "pending":
        if order.get("pay_url"):
            keyboard.row(btn("💳 Перейти к оплате", url=order["pay_url"]))
        keyboard.row(btn("✅ Проверить оплату", f"ord:check:{order['id']}"))
        keyboard.row(btn("❌ Отменить заказ", f"ord:cancel:{order['id']}"))
    elif status == "paid":
        keyboard.row(btn("🔄 Проверить выдачу", f"ord:check:{order['id']}"))
        keyboard.row(btn("💬 Поддержка", "m:support"))
    else:
        keyboard.row(btn("🛒 Купить снова", "m:shop"))

    keyboard.row(btn("⬅️ К заказам", "m:orders"), btn("🏠 В меню", "m:main"))
    return "\n".join(lines), keyboard


async def show_order_card(ctx, order_id: int) -> None:
    order = await ctx.repo.get_order(order_id)
    if not order or int(order["user_id"]) != ctx.user_id:
        await ctx.reply("Заказ не найден.", Keyboard().row(btn("⬅️ В меню", "m:main")))
        return
    text, keyboard = order_card(order)
    await ctx.show(text, keyboard)


async def send_order_card(ctx, order_id: int) -> None:
    order = await ctx.repo.get_order(order_id)
    if not order or int(order["user_id"]) != ctx.user_id:
        await ctx.reply("Заказ не найден.", Keyboard().row(btn("⬅️ В меню", "m:main")))
        return
    text, keyboard = order_card(order)
    await ctx.reply(text, keyboard)


async def orders_list(ctx, page: int = 0) -> tuple[str, Keyboard]:
    total = await ctx.repo.count_user_orders(ctx.user_id)
    keyboard = Keyboard()
    if not total:
        keyboard.row(btn("🛒 В магазин", "m:shop"), btn("⬅️ В меню", "m:main"))
        return (
            "📦 <b>Мои заказы</b>\n\nПока нет покупок. Загляните в каталог — аккаунты выдаются сразу.",
            keyboard,
        )

    pages = max(1, (total + PAGE_SIZE - 1) // PAGE_SIZE)
    page = max(0, min(page, pages - 1))
    orders = await ctx.repo.list_user_orders(ctx.user_id, limit=PAGE_SIZE, offset=page * PAGE_SIZE)
    for order in orders:
        emoji, _ = STATUS_LABELS.get(order["status"], ("•", ""))
        title = order.get("product_title") or "Товар"
        keyboard.row(
            btn(
                f"{emoji} #{order['id']} · {title} · {fmt_money(int(order['total_kop']))}",
                f"ord:view:{order['id']}",
            )
        )
    if pages > 1:
        nav: list = []
        if page > 0:
            nav.append(btn("◀️", f"m:orders:{page - 1}"))
        nav.append(btn(f"{page + 1} / {pages}", "noop"))
        if page < pages - 1:
            nav.append(btn("▶️", f"m:orders:{page + 1}"))
        keyboard.row(*nav)
    keyboard.row(btn("🏠 В меню", "m:main"))
    return f"📦 <b>Мои заказы</b>\n\nВсего покупок: <b>{total}</b>\nВыберите заказ 👇", keyboard


@router.message(Command("orders"))
async def cmd_orders(ctx) -> None:
    text, keyboard = await orders_list(ctx, 0)
    await ctx.reply(text, keyboard)


@router.callback(Callback("m:orders"))
async def cb_orders(ctx) -> None:
    await ctx.answer()
    parts = (ctx.callback.data or "").split(":")
    page = int(parts[2]) if len(parts) > 2 and parts[2].isdigit() else 0
    text, keyboard = await orders_list(ctx, page)
    await ctx.show(text, keyboard)


@router.callback(Callback("ord:view:"))
async def cb_view(ctx) -> None:
    parts = (ctx.callback.data or "").split(":")
    if len(parts) < 3 or not parts[2].isdigit():
        await ctx.answer("Заказ не найден", alert=True)
        return
    await ctx.answer()
    await show_order_card(ctx, int(parts[2]))


@router.callback(Callback("ord:creds:"))
async def cb_creds(ctx) -> None:
    parts = (ctx.callback.data or "").split(":")
    if len(parts) < 3 or not parts[2].isdigit():
        await ctx.answer("Заказ не найден", alert=True)
        return
    order = await ctx.repo.get_order(int(parts[2]))
    if not order or int(order["user_id"]) != ctx.user_id:
        await ctx.answer("Заказ не найден", alert=True)
        return
    credentials = order.get("credentials")
    if not credentials:
        await ctx.answer("Данные ещё не выданы", alert=True)
        return
    await ctx.answer("Отправляю данные")
    title = h(order.get("product_title") or "Товар")
    await ctx.reply(
        f"🔑 <b>Заказ #{order['id']}</b> · {title} × {order['qty']}\n\n"
        f"{credentials_block(credentials)}\n\n"
        "Нажмите на блок с данными, чтобы скопировать.",
        Keyboard().row(btn("⬅️ К заказам", "m:orders"), btn("🏠 В меню", "m:main")),
    )
