"""Главный экран админки, статистика, логи, экспорт, админы."""
from __future__ import annotations

from app.core.filters import AnyContent, Callback, CallbackExact, Command
from app.core.keyboards import Keyboard, btn
from app.core.router import Router
from app.handlers.admin.common import (
    admin_log,
    cancel_keyboard,
    csv_bytes,
    dashboard_text,
    nav_keyboard,
    panel_keyboard,
)
from app.utils import fmt_dt_short, fmt_money, h

router = Router("admin-panel")


async def render_dashboard(ctx) -> tuple[str, Keyboard]:
    stats = await ctx.repo.orders_stats()
    users = await ctx.repo.count_users()
    users_today = await ctx.repo.count_users(today=True)
    stock = await ctx.repo.total_available()
    return dashboard_text(stats, users, users_today, stock), panel_keyboard()


@router.message(Command("admin"))
async def cmd_admin(ctx) -> None:
    if not ctx.is_admin:
        await ctx.reply("Команда доступна только администраторам.")
        return
    await ctx.fsm.clear()
    text, keyboard = await render_dashboard(ctx)
    await ctx.reply(text, keyboard)


@router.callback(CallbackExact("ad:panel"))
async def cb_panel(ctx) -> None:
    await ctx.answer()
    await ctx.fsm.clear()
    text, keyboard = await render_dashboard(ctx)
    await ctx.show(text, keyboard)


@router.callback(CallbackExact("ad:stats"))
async def cb_stats(ctx) -> None:
    await ctx.answer()
    stats = await ctx.repo.orders_stats()
    days = await ctx.repo.revenue_by_day(7)
    top = await ctx.repo.top_products(5)
    products = await ctx.repo.list_products()
    stock_rows = []
    for product in products:
        stock_rows.append(
            f"• {product['emoji']} {h(product['title'])}: "
            f"{int(product.get('stock_available') or 0)} шт."
        )
    lines = [
        "📈 <b>Статистика</b>",
        "",
        f"💵 Выручка всего: <b>{fmt_money(int(stats.get('revenue') or 0))}</b>",
        f"📅 За 7 дней: {fmt_money(int(stats.get('revenue_week') or 0))}",
        f"🌤 Сегодня: {fmt_money(int(stats.get('revenue_today') or 0))}",
        f"💳 Пополнения: {fmt_money(int(stats.get('topup_total') or 0))}",
        f"🧮 Средний чек: {fmt_money(int(stats.get('avg_check') or 0))}",
        f"🧾 Заказов: {int(stats.get('total') or 0)} · "
        f"оплачено {int(stats.get('paid') or 0)} · "
        f"отменено {int(stats.get('canceled') or 0)}",
        "",
        "📊 <b>По дням:</b>",
    ]
    if days:
        for row in days:
            lines.append(f"• {row['day']}: {fmt_money(int(row['revenue']))} ({row['orders']} зак.)")
    else:
        lines.append("• пока нет оплаченных заказов")
    lines += ["", "🏆 <b>Топ товаров:</b>"]
    if top:
        for row in top:
            lines.append(f"• {h(row['title'])}: {row['orders']} шт. · {fmt_money(int(row['revenue']))}")
    else:
        lines.append("• пока нет продаж")
    lines += ["", "🗃 <b>Остатки:</b>"] + (stock_rows or ["• товаров нет"])
    keyboard = nav_keyboard("ad:panel")
    await ctx.show("\n".join(lines), keyboard)


@router.callback(CallbackExact("ad:logs"))
async def cb_logs(ctx) -> None:
    await ctx.answer()
    logs = await ctx.repo.recent_logs(15)
    lines = ["📜 <b>Последние действия</b>", ""]
    if not logs:
        lines.append("Пока пусто.")
    for row in logs:
        lines.append(
            f"• {fmt_dt_short(row['created_at'])} · <code>{row['admin_id']}</code> · "
            f"{h(row['action'])}"
        )
        if row.get("details"):
            lines.append(f"  <i>{h(str(row['details'])[:120])}</i>")
    await ctx.show("\n".join(lines), nav_keyboard("ad:panel"))


@router.callback(CallbackExact("ad:export"))
async def cb_export(ctx) -> None:
    await ctx.answer()
    keyboard = Keyboard()
    keyboard.row(btn("🧾 Заказы (CSV)", "ad:export:orders"))
    keyboard.row(btn("🗃 Склад (CSV)", "ad:export:stock"))
    keyboard.row(btn("👥 Пользователи (CSV)", "ad:export:users"))
    keyboard.row(btn("⬅️ Назад", "ad:panel"))
    await ctx.show(
        "📤 <b>Экспорт данных</b>\n\nВыберите, что выгрузить в CSV (Excel-совместимый).",
        keyboard,
    )


@router.callback(Callback("ad:export:orders"))
async def cb_export_orders(ctx) -> None:
    await ctx.answer("Готовлю файл…")
    rows = await ctx.repo.export_orders()
    data = csv_bytes(
        rows,
        [
            ("id", "ID"),
            ("user_id", "Telegram ID"),
            ("user_username", "Username"),
            ("kind", "Тип"),
            ("product_title", "Товар"),
            ("qty", "Кол-во"),
            ("total_kop", "Сумма, коп"),
            ("method", "Способ"),
            ("status", "Статус"),
            ("created_at", "Создан"),
            ("paid_at", "Оплачен"),
            ("credentials", "Данные"),
        ],
    )
    await ctx.api.send_document(
        ctx.chat_id, "orders.csv", data, caption=f"🧾 Заказы: {len(rows)} шт."
    )
    await admin_log(ctx, "export_orders", f"{len(rows)} строк")


@router.callback(Callback("ad:export:stock"))
async def cb_export_stock(ctx) -> None:
    await ctx.answer("Готовлю файл…")
    rows = await ctx.repo.export_stock()
    data = csv_bytes(
        rows,
        [
            ("id", "ID"),
            ("product_id", "Товар ID"),
            ("credentials", "Логин:пароль"),
            ("status", "Статус"),
            ("created_at", "Добавлен"),
            ("sold_at", "Продан"),
        ],
    )
    await ctx.api.send_document(ctx.chat_id, "stock.csv", data, caption=f"🗃 Склад: {len(rows)} шт.")
    await admin_log(ctx, "export_stock", f"{len(rows)} строк")


@router.callback(Callback("ad:export:users"))
async def cb_export_users(ctx) -> None:
    await ctx.answer("Готовлю файл…")
    rows = await ctx.repo.db.fetchall("SELECT * FROM users ORDER BY id")
    data = csv_bytes(
        rows,
        [
            ("tg_id", "Telegram ID"),
            ("username", "Username"),
            ("first_name", "Имя"),
            ("balance_kop", "Баланс, коп"),
            ("total_spent_kop", "Потрачено, коп"),
            ("orders_count", "Заказов"),
            ("is_banned", "Забанен"),
            ("created_at", "Регистрация"),
        ],
    )
    await ctx.api.send_document(
        ctx.chat_id, "users.csv", data, caption=f"👥 Пользователи: {len(rows)} шт."
    )
    await admin_log(ctx, "export_users", f"{len(rows)} строк")


@router.callback(CallbackExact("ad:admins"))
async def cb_admins(ctx) -> None:
    await ctx.answer()
    admins = await ctx.repo.list_admins()
    ids = list(ctx.config.admin_ids)
    for row in admins:
        if int(row["tg_id"]) not in ids:
            ids.append(int(row["tg_id"]))
    keyboard = Keyboard()
    lines = ["🛡 <b>Администраторы</b>", ""]
    for tg_id in ids:
        row = await ctx.repo.get_user(tg_id)
        name = (row or {}).get("first_name") or "—"
        username = (row or {}).get("username")
        lines.append(f"• <code>{tg_id}</code> {h(name)} {('@' + h(username)) if username else ''}")
        if tg_id not in ctx.config.admin_ids:
            keyboard.row(btn(f"🗑 Убрать {tg_id}", f"ad:admins:{tg_id}:del"))
    keyboard.row(btn("➕ Добавить админа", "ad:admins:add"))
    keyboard.row(btn("⬅️ Назад", "ad:panel"))
    lines += [
        "",
        "Админы из .env (ADMIN_IDS) убрать нельзя.",
    ]
    await ctx.show("\n".join(lines), keyboard)


@router.callback(Callback("ad:admins:add"))
async def cb_admin_add(ctx) -> None:
    await ctx.answer()
    await ctx.fsm.set("admin:admins:add")
    await ctx.show(
        "➕ <b>Добавление администратора</b>\n\n"
        "Отправьте Telegram ID пользователя (число).\n"
        "Пользователь должен хотя бы раз запустить бота.",
        cancel_keyboard("ad:admins"),
    )


@router.message(AnyContent(), state="admin:admins:add")
async def admin_add_input(ctx) -> None:
    raw = (ctx.text or "").strip().lstrip("@")
    if not raw.isdigit():
        await ctx.reply("Нужен числовой Telegram ID. Попробуйте ещё раз.")
        return
    tg_id = int(raw)
    user = await ctx.repo.get_user(tg_id)
    if not user:
        await ctx.reply("Пользователь не найден. Он должен сначала написать боту /start.")
        return
    await ctx.repo.set_admin(tg_id, True)
    await ctx.fsm.clear()
    await admin_log(ctx, "add_admin", str(tg_id))
    await ctx.reply(
        f"✅ Пользователь <code>{tg_id}</code> теперь администратор.",
        Keyboard().row(btn("⬅️ К админам", "ad:admins"), btn("🏠 Панель", "ad:panel")),
    )


@router.callback(Callback("ad:admins:"))
async def cb_admin_del(ctx) -> None:
    parts = (ctx.callback.data or "").split(":")
    if len(parts) < 4 or not parts[2].isdigit():
        await ctx.answer("Некорректный запрос", alert=True)
        return
    tg_id = int(parts[2])
    if tg_id in ctx.config.admin_ids:
        await ctx.answer("Этот админ задан в .env — уберите его там", alert=True)
        return
    await ctx.repo.set_admin(tg_id, False)
    await admin_log(ctx, "remove_admin", str(tg_id))
    await ctx.answer("Права сняты")
    await cb_admins(ctx)
