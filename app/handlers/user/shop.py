"""Каталог товаров и карточка товара."""
from __future__ import annotations

from app.core.filters import Callback, Command
from app.core.keyboards import Keyboard, btn
from app.core.router import Router
from app.services.restock import RestockError, set_subscription
from app.utils import fmt_money, h, plural

router = Router("user-shop")
PAGE_SIZE = 8
MAX_QTY = 10


async def build_catalog(ctx, page: int = 0) -> tuple[str, Keyboard]:
    products = await ctx.repo.list_products(active_only=True)
    keyboard = Keyboard()
    if not products:
        keyboard.row(btn("⬅️ В меню", "m:main"))
        return (
            "🛒 <b>Каталог</b>\n\nПока нет доступных товаров. Загляните чуть позже.",
            keyboard,
        )

    pages = max(1, (len(products) + PAGE_SIZE - 1) // PAGE_SIZE)
    page = max(0, min(page, pages - 1))
    chunk = products[page * PAGE_SIZE : (page + 1) * PAGE_SIZE]

    for product in chunk:
        stock = int(product.get("stock_available") or 0)
        price = fmt_money(int(product["price_kop"]))
        suffix = "" if stock else " · нет в наличии"
        keyboard.row(
            btn(f"{product['emoji']} {product['title']} · {price}{suffix}", f"p:open:{product['id']}")
        )

    if pages > 1:
        nav: list = []
        if page > 0:
            nav.append(btn("◀️", f"m:shop:{page - 1}"))
        nav.append(btn(f"{page + 1} / {pages}", "noop"))
        if page < pages - 1:
            nav.append(btn("▶️", f"m:shop:{page + 1}"))
        keyboard.row(*nav)

    keyboard.row(btn("⬅️ В меню", "m:main"))
    total_stock = sum(int(p.get("stock_available") or 0) for p in products)
    text = (
        "🛒 <b>Каталог аккаунтов</b>\n\n"
        f"В наличии: <b>{total_stock}</b> "
        f"{plural(total_stock, 'аккаунт', 'аккаунта', 'аккаунтов')}\n\n"
        "Выберите товар, чтобы посмотреть описание и цену 👇"
    )
    return text, keyboard


async def product_card(ctx, product: dict, qty: int = 1) -> tuple[str, Keyboard]:
    product_id = int(product["id"])
    stock = int(product.get("stock_available") or 0)
    price = int(product["price_kop"])
    limit = max(0, min(MAX_QTY, stock))
    qty = max(1, min(qty, limit or 1))
    total = price * qty

    keyboard = Keyboard()
    if stock > 0:
        keyboard.row(
            btn("➖", f"q:{product_id}:{max(1, qty - 1)}"),
            btn(f"{qty} шт.", "noop"),
            btn("➕", f"q:{product_id}:{min(limit, qty + 1)}"),
        )
        keyboard.row(btn(f"💳 Купить · {fmt_money(total)}", f"buy:{product_id}"))
    else:
        if ctx.chat_id == ctx.user_id:
            subscribed = await ctx.repo.db.fetchval(
                "SELECT 1 FROM restock_subscriptions WHERE product_id = ? AND user_id = ?",
                (product_id, ctx.user_id),
            )
            text = "🔕 Отписаться от поступления" if subscribed else "🔔 Сообщить о поступлении"
            keyboard.row(btn(text, f"watch:{product_id}:{0 if subscribed else 1}"))
        else:
            keyboard.row(btn("🚫 Нет в наличии", "noop"))
    keyboard.row(btn("⬅️ Каталог", "m:shop"))

    description = product.get("description") or ""
    warranty = product.get("warranty") or "—"
    lines = [
        f"{product['emoji']} <b>{h(product['title'])}</b>",
        "",
    ]
    if description:
        lines += [h(description), ""]
    lines += [
        f"💰 Цена: <b>{fmt_money(price)}</b> за 1 шт.",
        f"📦 В наличии: <b>{stock}</b> шт.",
        f"🛡 Гарантия: {h(warranty)}",
    ]
    if stock:
        lines += ["", f"🧮 Итого за {qty} шт.: <b>{fmt_money(total)}</b>"]
    else:
        lines += ["", "Товар закончился. Подпишитесь, чтобы узнать о поступлении."]
    return "\n".join(lines), keyboard


@router.message(Command("shop"))
async def cmd_shop(ctx) -> None:
    text, keyboard = await build_catalog(ctx, 0)
    await ctx.reply(text, keyboard)


@router.callback(Callback("m:shop"))
async def cb_shop(ctx) -> None:
    await ctx.answer()
    parts = (ctx.callback.data or "").split(":")
    page = int(parts[2]) if len(parts) > 2 and parts[2].isdigit() else 0
    text, keyboard = await build_catalog(ctx, page)
    await ctx.show(text, keyboard)


@router.callback(Callback("p:open:"))
async def cb_open_product(ctx) -> None:
    parts = (ctx.callback.data or "").split(":")
    if len(parts) < 3 or not parts[2].isdigit():
        await ctx.answer("Товар не найден", alert=True)
        return
    await open_product(ctx, int(parts[2]))


async def open_product(ctx, product_id: int) -> None:
    product = await ctx.repo.get_product(product_id)
    if not product or not product.get("is_active"):
        if ctx.is_callback:
            await ctx.answer("Товар недоступен", alert=True)
        else:
            await ctx.reply("Товар недоступен.", Keyboard().row(btn("🛒 Каталог", "m:shop")))
        return
    if ctx.is_callback:
        await ctx.answer()
    await ctx.fsm.update(product_id=int(product["id"]), qty=1)
    text, keyboard = await product_card(ctx, product, 1)
    await ctx.show(text, keyboard)


@router.callback(Callback("q:"))
async def cb_qty(ctx) -> None:
    parts = (ctx.callback.data or "").split(":")
    if len(parts) < 3 or not parts[1].isdigit() or not parts[2].isdigit():
        await ctx.answer("Некорректное количество", alert=True)
        return
    product = await ctx.repo.get_product(int(parts[1]))
    if not product:
        await ctx.answer("Товар не найден", alert=True)
        return
    qty = int(parts[2])
    await ctx.answer()
    await ctx.fsm.update(product_id=int(product["id"]), qty=qty)
    text, keyboard = await product_card(ctx, product, qty)
    await ctx.show(text, keyboard)


@router.callback(Callback("watch:"))
async def cb_restock(ctx) -> None:
    parts = (ctx.callback.data or "").split(":")
    if ctx.chat_id != ctx.user_id or len(parts) != 3 or not parts[1].isascii() or not parts[1].isdigit() or len(parts[1]) > 18 or parts[2] not in {"0", "1"}:
        await ctx.answer("Откройте карточку в личном чате с ботом.", alert=True)
        return
    product_id, enabled = int(parts[1]), parts[2] == "1"
    try:
        await set_subscription(ctx.app, ctx.user_id, product_id, enabled)
    except RestockError as error:
        await ctx.answer(str(error), alert=True)
        return
    await ctx.answer("Сообщим о поступлении" if enabled else "Подписка отменена")
    product = await ctx.repo.get_product(product_id)
    if product and product["is_active"]:
        await ctx.show(*(await product_card(ctx, product)))
