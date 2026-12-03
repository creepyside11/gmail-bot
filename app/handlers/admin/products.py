"""Управление товарами."""
from __future__ import annotations

from app.core.filters import AnyContent, Callback, CallbackExact
from app.core.keyboards import Keyboard, btn
from app.core.router import Router
from app.handlers.admin.common import admin_log, cancel_keyboard
from app.utils import fmt_money, h, parse_money

router = Router("admin-products")

FIELD_TITLES = {
    "price": "цену",
    "title": "название",
    "description": "описание",
    "warranty": "гарантию",
    "emoji": "эмодзи",
}


async def products_list(ctx) -> tuple[str, Keyboard]:
    products = await ctx.repo.list_products()
    keyboard = Keyboard()
    lines = ["🛍 <b>Товары</b>", ""]
    if not products:
        lines.append("Товаров пока нет — добавьте первый.")
    for product in products:
        status = "🟢" if product.get("is_active") else "⚪️"
        lines.append(
            f"{status} <b>#{product['id']}</b> {product['emoji']} {h(product['title'])} · "
            f"{fmt_money(int(product['price_kop']))} · склад {int(product.get('stock_available') or 0)}"
        )
        keyboard.row(btn(f"{status} {product['emoji']} {product['title']}", f"ad:prod:{product['id']}"))
    keyboard.row(btn("➕ Добавить товар", "ad:prod:add"))
    keyboard.row(btn("⬅️ Назад", "ad:panel"))
    return "\n".join(lines), keyboard


async def product_card(ctx, product_id: int) -> tuple[str, Keyboard] | None:
    product = await ctx.repo.get_product(product_id)
    if not product:
        return None
    breakdown = await ctx.repo.stock_breakdown(product_id)
    keyboard = Keyboard()
    keyboard.row(btn("💰 Цена", f"ad:prod:{product_id}:edit:price"), btn("✏️ Название", f"ad:prod:{product_id}:edit:title"))
    keyboard.row(btn("📝 Описание", f"ad:prod:{product_id}:edit:description"), btn("🛡 Гарантия", f"ad:prod:{product_id}:edit:warranty"))
    keyboard.row(btn("😀 Эмодзи", f"ad:prod:{product_id}:edit:emoji"), btn("🗃 Склад", f"ad:stock:{product_id}"))
    keyboard.row(
        btn(
            "🔁 Скрыть" if product.get("is_active") else "🔁 Показать",
            f"ad:prod:{product_id}:toggle",
        ),
        btn("🗑 Удалить", f"ad:prod:{product_id}:del"),
    )
    keyboard.row(btn("⬅️ К товарам", "ad:prod"), btn("🏠 Панель", "ad:panel"))
    description = product.get("description") or "—"
    text = (
        f"🛍 <b>Товар #{product['id']}</b>\n\n"
        f"{product['emoji']} <b>{h(product['title'])}</b>\n"
        f"💰 Цена: <b>{fmt_money(int(product['price_kop']))}</b>\n"
        f"📦 Склад: свободно {breakdown.get('available', 0)} · "
        f"забронировано {breakdown.get('reserved', 0)} · продано {breakdown.get('sold', 0)}\n"
        f"🛡 Гарантия: {h(product.get('warranty') or '—')}\n"
        f"🔁 Статус: {'активен' if product.get('is_active') else 'скрыт'}\n\n"
        f"📝 <b>Описание:</b>\n{h(description)}"
    )
    return text, keyboard


@router.callback(CallbackExact("ad:prod"))
async def cb_products(ctx) -> None:
    await ctx.answer()
    text, keyboard = await products_list(ctx)
    await ctx.show(text, keyboard)


@router.callback(CallbackExact("ad:prod:add"))
async def cb_product_add(ctx) -> None:
    await ctx.answer()
    await ctx.fsm.set("admin:prod:add")
    await ctx.fsm.set_data({"step": "title"})
    await ctx.show(
        "➕ <b>Новый товар</b>\n\n"
        "Шаг 1 из 3. Отправьте название товара.\n"
        "Например: <code>Gmail — отлежка 60 дней</code>",
        cancel_keyboard("ad:prod"),
    )


@router.message(AnyContent(), state="admin:prod:add")
async def product_add_step(ctx) -> None:
    data = await ctx.fsm.data()
    step = data.get("step")
    text = (ctx.text or "").strip()

    if step == "title":
        if len(text) < 3:
            await ctx.reply("Название слишком короткое. Минимум 3 символа.")
            return
        await ctx.fsm.update(title=text, step="price")
        await ctx.reply(
            f"✅ Название: <b>{h(text)}</b>\n\n"
            "Шаг 2 из 3. Отправьте цену в рублях, например <code>490</code>.",
            cancel_keyboard("ad:prod"),
        )
        return

    if step == "price":
        price = parse_money(text)
        if not price or price <= 0:
            await ctx.reply("Не понял цену. Введите число больше нуля, например <code>490</code>.")
            return
        await ctx.fsm.update(price_kop=price, step="description")
        await ctx.reply(
            f"✅ Цена: <b>{fmt_money(price)}</b>\n\n"
            "Шаг 3 из 3. Отправьте описание товара.\n"
            "Можно отправить <code>-</code>, чтобы пропустить.",
            cancel_keyboard("ad:prod"),
        )
        return

    if step == "description":
        description = "" if text in {"-", "—", ""} else text
        product_id = await ctx.repo.create_product(
            title=str(data.get("title") or "Товар"),
            price_kop=int(data.get("price_kop") or 0),
            description=description,
            emoji="📧",
            warranty="",
        )
        await ctx.fsm.clear()
        await admin_log(ctx, "create_product", f"#{product_id} {data.get('title')}")
        card = await product_card(ctx, product_id)
        if card:
            await ctx.reply(
                "✅ Товар создан! Добавьте аккаунты на склад.\n\n" + card[0], card[1]
            )
        else:
            await ctx.reply("✅ Товар создан.", Keyboard().row(btn("🛍 К товарам", "ad:prod")))
        return


@router.callback(Callback("ad:prod:"))
async def cb_product_action(ctx) -> None:
    parts = (ctx.callback.data or "").split(":")
    if len(parts) < 3 or not parts[2].isdigit():
        await ctx.answer("Некорректный запрос", alert=True)
        return
    product_id = int(parts[2])
    action = parts[3] if len(parts) > 3 else ""

    if not action:
        await ctx.answer()
        card = await product_card(ctx, product_id)
        if not card:
            await ctx.answer("Товар не найден", alert=True)
            return
        await ctx.show(*card)
        return

    if action == "toggle":
        product = await ctx.repo.get_product(product_id)
        if not product:
            await ctx.answer("Товар не найден", alert=True)
            return
        await ctx.repo.update_product(product_id, is_active=0 if product.get("is_active") else 1)
        await admin_log(ctx, "toggle_product", f"#{product_id}")
        await ctx.answer("Готово")
        card = await product_card(ctx, product_id)
        if card:
            await ctx.show(*card)
        return

    if action == "del":
        if len(parts) > 4 and parts[4] == "yes":
            await ctx.repo.delete_product(product_id)
            await admin_log(ctx, "delete_product", f"#{product_id}")
            await ctx.answer("Товар удалён")
            text, keyboard = await products_list(ctx)
            await ctx.show(text, keyboard)
            return
        await ctx.answer()
        keyboard = Keyboard()
        keyboard.row(btn("🗑 Да, удалить", f"ad:prod:{product_id}:del:yes"))
        keyboard.row(btn("⬅️ Отмена", f"ad:prod:{product_id}"))
        await ctx.show(
            "⚠️ <b>Удалить товар?</b>\n\n"
            f"Товар #{product_id} и все аккаунты на его складе будут удалены безвозвратно.",
            keyboard,
        )
        return

    if action == "edit" and len(parts) > 4:
        field = parts[4]
        if field not in FIELD_TITLES:
            await ctx.answer("Неизвестное поле", alert=True)
            return
        await ctx.answer()
        await ctx.fsm.set("admin:prod:edit")
        await ctx.fsm.set_data({"product_id": product_id, "field": field})
        hint = {
            "price": "Отправьте новую цену в рублях, например <code>590</code>.",
            "title": "Отправьте новое название товара.",
            "description": "Отправьте новое описание (или <code>-</code>, чтобы очистить).",
            "warranty": "Отправьте текст гарантии, например <code>48 часов</code>.",
            "emoji": "Отправьте эмодзи, например 📧",
        }[field]
        await ctx.show(
            f"✏️ <b>Изменение: {FIELD_TITLES[field]}</b>\n\n{hint}",
            cancel_keyboard(f"ad:prod:{product_id}"),
        )
        return

    await ctx.answer("Неизвестное действие", alert=True)


@router.message(AnyContent(), state="admin:prod:edit")
async def product_edit_input(ctx) -> None:
    data = await ctx.fsm.data()
    product_id = int(data.get("product_id") or 0)
    field = str(data.get("field") or "")
    text = (ctx.text or "").strip()
    product = await ctx.repo.get_product(product_id)
    if not product:
        await ctx.fsm.clear()
        await ctx.reply("Товар не найден.", Keyboard().row(btn("🛍 К товарам", "ad:prod")))
        return

    if field == "price":
        price = parse_money(text)
        if not price or price <= 0:
            await ctx.reply("Не понял цену. Введите число, например <code>590</code>.")
            return
        await ctx.repo.update_product(product_id, price_kop=price)
    elif field == "title":
        if len(text) < 3:
            await ctx.reply("Название слишком короткое.")
            return
        await ctx.repo.update_product(product_id, title=text)
    elif field == "description":
        await ctx.repo.update_product(product_id, description="" if text in {"-", "—"} else text)
    elif field == "warranty":
        await ctx.repo.update_product(product_id, warranty=text)
    elif field == "emoji":
        if not text:
            await ctx.reply("Отправьте эмодзи.")
            return
        await ctx.repo.update_product(product_id, emoji=text[:4])
    else:
        await ctx.fsm.clear()
        await ctx.reply("Неизвестное поле.", Keyboard().row(btn("🛍 К товарам", "ad:prod")))
        return

    await ctx.fsm.clear()
    await admin_log(ctx, "edit_product", f"#{product_id} {field}")
    card = await product_card(ctx, product_id)
    if card:
        await ctx.reply("✅ Сохранено.\n\n" + card[0], card[1])
