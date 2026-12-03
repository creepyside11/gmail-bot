"""Управление складом аккаунтов."""
from __future__ import annotations

from app.core.filters import AnyContent, Callback, CallbackExact
from app.core.keyboards import Keyboard, btn
from app.core.router import Router
from app.handlers.admin.common import admin_log, cancel_keyboard, csv_bytes
from app.utils import fmt_dt_short, fmt_money, h, mask_credentials, parse_stock_lines

router = Router("admin-stock")


async def stock_overview(ctx) -> tuple[str, Keyboard]:
    products = await ctx.repo.list_products()
    keyboard = Keyboard()
    lines = ["🗃 <b>Склад</b>", ""]
    if not products:
        lines.append("Сначала добавьте товар в разделе «Товары».")
    total = 0
    for product in products:
        breakdown = await ctx.repo.stock_breakdown(int(product["id"]))
        available = breakdown.get("available", 0)
        total += available
        lines.append(
            f"{product['emoji']} <b>{h(product['title'])}</b>\n"
            f"   свободно {available} · продано {breakdown.get('sold', 0)}"
        )
        keyboard.row(btn(f"{product['emoji']} {product['title']} · {available} шт.", f"ad:stock:{product['id']}"))
    keyboard.row(btn("⬅️ Назад", "ad:panel"))
    lines += ["", f"Всего свободных аккаунтов: <b>{total}</b>"]
    return "\n".join(lines), keyboard


async def stock_card(ctx, product_id: int) -> tuple[str, Keyboard] | None:
    product = await ctx.repo.get_product(product_id)
    if not product:
        return None
    breakdown = await ctx.repo.stock_breakdown(product_id)
    keyboard = Keyboard()
    keyboard.row(btn("➕ Добавить аккаунты", f"ad:stock:{product_id}:add"))
    keyboard.row(btn("📋 Показать свободные", f"ad:stock:{product_id}:list"), btn("📤 CSV", f"ad:stock:{product_id}:export"))
    keyboard.row(btn("🗑 Очистить свободные", f"ad:stock:{product_id}:clear"))
    keyboard.row(btn("⬅️ К складу", "ad:stock"), btn("🏠 Панель", "ad:panel"))
    text = (
        f"🗃 <b>Склад</b> · {product['emoji']} {h(product['title'])}\n\n"
        f"✅ Свободно: <b>{breakdown.get('available', 0)}</b>\n"
        f"⏳ Забронировано: {breakdown.get('reserved', 0)}\n"
        f"💰 Продано: {breakdown.get('sold', 0)}\n\n"
        f"💵 Цена: {fmt_money(int(product['price_kop']))}\n\n"
        "Добавляйте аккаунты в формате <code>логин:пароль</code> — по одному в строке."
    )
    return text, keyboard


@router.callback(CallbackExact("ad:stock"))
async def cb_stock(ctx) -> None:
    await ctx.answer()
    text, keyboard = await stock_overview(ctx)
    await ctx.show(text, keyboard)


@router.callback(Callback("ad:stock:"))
async def cb_stock_action(ctx) -> None:
    parts = (ctx.callback.data or "").split(":")
    if len(parts) < 3 or not parts[2].isdigit():
        await ctx.answer("Некорректный запрос", alert=True)
        return
    product_id = int(parts[2])
    action = parts[3] if len(parts) > 3 else ""
    product = await ctx.repo.get_product(product_id)
    if not product:
        await ctx.answer("Товар не найден", alert=True)
        return

    if not action:
        await ctx.answer()
        card = await stock_card(ctx, product_id)
        if card:
            await ctx.show(*card)
        return

    if action == "add":
        await ctx.answer()
        await ctx.fsm.set("admin:stock:add")
        await ctx.fsm.set_data({"product_id": product_id})
        await ctx.show(
            f"➕ <b>Добавление аккаунтов</b>\n"
            f"Товар: {product['emoji']} {h(product['title'])}\n\n"
            "Отправьте список — по одному аккаунту в строке:\n"
            "<code>user1@gmail.com:pass123\nuser2@gmail.com:pass456</code>\n\n"
            "Дубликаты и строки без «:» будут пропущены.",
            cancel_keyboard(f"ad:stock:{product_id}"),
        )
        return

    if action == "list":
        await ctx.answer()
        items = await ctx.repo.list_stock(product_id, "available", limit=10)
        total = await ctx.repo.count_stock(product_id, "available")
        keyboard = Keyboard()
        lines = [f"📋 <b>Свободные аккаунты</b> · {h(product['title'])}", ""]
        if not items:
            lines.append("Склад пуст.")
        for item in items:
            lines.append(f"• <code>{h(mask_credentials(item['credentials']))}</code> · {fmt_dt_short(item['created_at'])}")
            keyboard.row(btn(f"🗑 #{item['id']} удалить", f"ad:stock:{product_id}:del:{item['id']}"))
        if total > len(items):
            lines.append(f"\n…и ещё {total - len(items)}. Полный список — в CSV.")
        keyboard.row(btn("⬅️ Назад", f"ad:stock:{product_id}"), btn("🏠 Панель", "ad:panel"))
        await ctx.show("\n".join(lines), keyboard)
        return

    if action == "export":
        await ctx.answer("Готовлю файл…")
        rows = await ctx.repo.export_stock(product_id)
        data = csv_bytes(
            rows,
            [
                ("id", "ID"),
                ("credentials", "Логин:пароль"),
                ("status", "Статус"),
                ("created_at", "Добавлен"),
                ("sold_at", "Продан"),
            ],
        )
        await ctx.api.send_document(
            ctx.chat_id,
            f"stock_{product_id}.csv",
            data,
            caption=f"🗃 Склад «{h(product['title'])}»: {len(rows)} шт.",
        )
        await admin_log(ctx, "export_stock", f"#{product_id} {len(rows)}")
        return

    if action == "clear":
        if len(parts) > 4 and parts[4] == "yes":
            removed = await ctx.repo.clear_available_stock(product_id)
            await admin_log(ctx, "clear_stock", f"#{product_id} {removed}")
            await ctx.answer(f"Удалено {removed} шт.")
            card = await stock_card(ctx, product_id)
            if card:
                await ctx.show(*card)
            return
        await ctx.answer()
        keyboard = Keyboard()
        keyboard.row(btn("🗑 Да, очистить", f"ad:stock:{product_id}:clear:yes"))
        keyboard.row(btn("⬅️ Отмена", f"ad:stock:{product_id}"))
        await ctx.show(
            "⚠️ <b>Очистить свободные аккаунты?</b>\n\n"
            f"Товар: {h(product['title'])}\n"
            "Будут удалены только непроданные позиции. Действие необратимо.",
            keyboard,
        )
        return

    if action == "del" and len(parts) > 4 and parts[4].isdigit():
        removed = await ctx.repo.delete_stock_item(int(parts[4]))
        await ctx.answer("Удалено" if removed else "Не удалось удалить")
        items = await ctx.repo.list_stock(product_id, "available", limit=10)
        total = await ctx.repo.count_stock(product_id, "available")
        keyboard = Keyboard()
        lines = [f"📋 <b>Свободные аккаунты</b> · {h(product['title'])}", ""]
        if not items:
            lines.append("Склад пуст.")
        for item in items:
            lines.append(f"• <code>{h(mask_credentials(item['credentials']))}</code> · {fmt_dt_short(item['created_at'])}")
            keyboard.row(btn(f"🗑 #{item['id']} удалить", f"ad:stock:{product_id}:del:{item['id']}"))
        if total > len(items):
            lines.append(f"\n…и ещё {total - len(items)}. Полный список — в CSV.")
        keyboard.row(btn("⬅️ Назад", f"ad:stock:{product_id}"), btn("🏠 Панель", "ad:panel"))
        await ctx.show("\n".join(lines), keyboard)
        return

    await ctx.answer("Неизвестное действие", alert=True)


@router.message(AnyContent(), state="admin:stock:add")
async def stock_add_input(ctx) -> None:
    data = await ctx.fsm.data()
    product_id = int(data.get("product_id") or 0)
    product = await ctx.repo.get_product(product_id)
    if not product:
        await ctx.fsm.clear()
        await ctx.reply("Товар не найден.", Keyboard().row(btn("🗃 К складу", "ad:stock")))
        return

    valid, errors = parse_stock_lines(ctx.text or "")
    if not valid:
        await ctx.reply(
            "❌ Не нашёл ни одной строки формата <code>логин:пароль</code>.\n"
            "Проверьте формат и отправьте список ещё раз.",
            cancel_keyboard(f"ad:stock:{product_id}"),
        )
        return

    added, duplicates = await ctx.repo.add_stock(product_id, valid)
    await ctx.fsm.clear()
    await admin_log(ctx, "add_stock", f"#{product_id} +{added}")

    available = await ctx.repo.available_count(product_id)
    lines = [
        "✅ <b>Склад обновлён</b>",
        f"Товар: {product['emoji']} {h(product['title'])}",
        "",
        f"➕ Добавлено: <b>{added}</b>",
        f"♻️ Дубликаты: {len(duplicates)}",
        f"❌ Ошибки формата: {len(errors)}",
        f"📦 Теперь свободно: <b>{available}</b>",
    ]
    if errors:
        lines += ["", "Строки с ошибками (первые 5):"]
        lines += [f"<code>{h(line)}</code>" for line in errors[:5]]
    keyboard = Keyboard()
    keyboard.row(btn("➕ Добавить ещё", f"ad:stock:{product_id}:add"))
    keyboard.row(btn("🗃 К складу", f"ad:stock:{product_id}"), btn("🏠 Панель", "ad:panel"))
    await ctx.reply("\n".join(lines), keyboard)
