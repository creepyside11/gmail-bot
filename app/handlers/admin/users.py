"""Управление пользователями."""
from __future__ import annotations

from app.core.filters import AnyContent, Callback, CallbackExact
from app.core.keyboards import Keyboard, btn
from app.core.router import Router
from app.handlers.admin.common import admin_log
from app.services.notify import notify_user
from app.utils import fmt_dt, fmt_money, h, parse_money, short

router = Router("admin-users")

PAGE_SIZE = 8


async def users_page(ctx, page: int = 0) -> tuple[str, Keyboard]:
    total = await ctx.repo.count_users()
    pages = max(1, (total + PAGE_SIZE - 1) // PAGE_SIZE)
    page = max(0, min(page, pages - 1))
    users = await ctx.repo.list_users(offset=page * PAGE_SIZE, limit=PAGE_SIZE)
    keyboard = Keyboard()
    lines = [f"👥 <b>Пользователи</b> · всего {total}", ""]
    for user in users:
        flags = ""
        if user.get("is_banned"):
            flags += " 🚫"
        if user.get("is_admin"):
            flags += " 🛡"
        name = user.get("first_name") or "—"
        username = f" @{user['username']}" if user.get("username") else ""
        lines.append(
            f"• <code>{user['tg_id']}</code> {h(short(name, 20))}{h(username)} · "
            f"{fmt_money(int(user['balance_kop']))}{flags}"
        )
        keyboard.row(
            btn(f"{'🚫' if user.get('is_banned') else '👤'} {short(name, 18)} · {user['tg_id']}", f"ad:user:{user['tg_id']}")
        )
    if pages > 1:
        nav: list = []
        if page > 0:
            nav.append(btn("◀️", f"ad:users:{page - 1}"))
        nav.append(btn(f"{page + 1}/{pages}", "noop"))
        if page < pages - 1:
            nav.append(btn("▶️", f"ad:users:{page + 1}"))
        keyboard.row(*nav)
    keyboard.row(btn("🔍 Найти", "ad:users:find"))
    keyboard.row(btn("⬅️ Назад", "ad:panel"))
    return "\n".join(lines), keyboard


async def user_card(ctx, tg_id: int) -> tuple[str, Keyboard] | None:
    user = await ctx.repo.get_user(tg_id)
    if not user:
        return None
    stats = await ctx.repo.user_stats(tg_id)
    referrals = await ctx.repo.count_referrals(tg_id)
    keyboard = Keyboard()
    keyboard.row(
        btn("✅ Разбанить" if user.get("is_banned") else "🚫 Забанить", f"ad:user:{tg_id}:ban"),
        btn("💰 Баланс", f"ad:user:{tg_id}:balance"),
    )
    keyboard.row(btn("✉️ Написать", f"ad:user:{tg_id}:msg"))
    keyboard.row(
        btn("🛡 Снять админа" if user.get("is_admin") else "🛡 Сделать админом", f"ad:user:{tg_id}:admin")
    )
    keyboard.row(btn("⬅️ К пользователям", "ad:users"), btn("🏠 Панель", "ad:panel"))

    status = "🚫 забанен" if user.get("is_banned") else "✅ активен"
    if user.get("is_admin"):
        status += " · 🛡 админ"
    lines = [
        "👤 <b>Пользователь</b>",
        "",
        f"🆔 <code>{user['tg_id']}</code>",
        f"👤 {h(user.get('first_name') or '—')} {('@' + h(user['username'])) if user.get('username') else ''}",
        f"💰 Баланс: <b>{fmt_money(int(user['balance_kop']))}</b>",
        f"🧾 Заказов: {int(stats.get('orders') or 0)} на {fmt_money(int(stats.get('spent') or 0))}",
        f"👥 Рефералов: {referrals} · заработал {fmt_money(int(user.get('ref_earned_kop') or 0))}",
        f"🔗 Приглашён: <code>{user.get('referrer_id') or '—'}</code>",
        f"📌 Статус: {status}",
        f"📅 Регистрация: {fmt_dt(user.get('created_at'))}",
        f"🕐 Активность: {fmt_dt(user.get('last_seen_at'))}",
    ]
    if user.get("note"):
        lines.append(f"📝 {h(user['note'])}")
    return "\n".join(lines), keyboard


@router.callback(CallbackExact("ad:users"))
async def cb_users(ctx) -> None:
    await ctx.answer()
    text, keyboard = await users_page(ctx, 0)
    await ctx.show(text, keyboard)


@router.callback(Callback("ad:users:"))
async def cb_users_page(ctx) -> None:
    parts = (ctx.callback.data or "").split(":")
    if len(parts) < 3:
        await ctx.answer("Некорректный запрос", alert=True)
        return
    if parts[2] == "find":
        await ctx.answer()
        await ctx.fsm.set("admin:users:find")
        await ctx.show(
            "🔍 <b>Поиск пользователя</b>\n\nОтправьте Telegram ID или @username.",
            Keyboard().row(btn("❌ Отмена", "ad:users")),
        )
        return
    page = int(parts[2]) if parts[2].isdigit() else 0
    await ctx.answer()
    text, keyboard = await users_page(ctx, page)
    await ctx.show(text, keyboard)


@router.message(AnyContent(), state="admin:users:find")
async def users_find(ctx) -> None:
    query = (ctx.text or "").strip()
    await ctx.fsm.clear()
    users = await ctx.repo.search_users(query, limit=10)
    keyboard = Keyboard()
    lines = [f"🔍 <b>Поиск:</b> {h(query)}", ""]
    if not users:
        lines.append("Ничего не найдено.")
    for user in users:
        name = user.get("first_name") or "—"
        username = f" @{user['username']}" if user.get("username") else ""
        lines.append(
            f"• <code>{user['tg_id']}</code> {h(name)}{h(username)} · "
            f"{fmt_money(int(user['balance_kop']))}"
        )
        keyboard.row(btn(f"{name} · {user['tg_id']}", f"ad:user:{user['tg_id']}"))
    keyboard.row(btn("⬅️ К пользователям", "ad:users"), btn("🏠 Панель", "ad:panel"))
    await ctx.reply("\n".join(lines), keyboard)


@router.callback(Callback("ad:user:"))
async def cb_user_action(ctx) -> None:
    parts = (ctx.callback.data or "").split(":")
    if len(parts) < 3 or not parts[2].lstrip("-").isdigit():
        await ctx.answer("Некорректный запрос", alert=True)
        return
    tg_id = int(parts[2])
    action = parts[3] if len(parts) > 3 else ""
    user = await ctx.repo.get_user(tg_id)
    if not user:
        await ctx.answer("Пользователь не найден", alert=True)
        return

    if not action:
        await ctx.answer()
        card = await user_card(ctx, tg_id)
        if card:
            await ctx.show(*card)
        return

    if action == "ban":
        banned = not bool(user.get("is_banned"))
        await ctx.repo.set_ban(tg_id, banned)
        await admin_log(ctx, "ban_user" if banned else "unban_user", str(tg_id))
        await ctx.answer("Забанен" if banned else "Разбанен")
        card = await user_card(ctx, tg_id)
        if card:
            await ctx.show(*card)
        return

    if action == "admin":
        make_admin = not bool(user.get("is_admin"))
        if not make_admin and tg_id in ctx.config.admin_ids:
            await ctx.answer("Этот админ задан в .env", alert=True)
            return
        await ctx.repo.set_admin(tg_id, make_admin)
        await admin_log(ctx, "set_admin", f"{tg_id} -> {make_admin}")
        await ctx.answer("Права обновлены")
        card = await user_card(ctx, tg_id)
        if card:
            await ctx.show(*card)
        return

    if action == "balance":
        await ctx.answer()
        await ctx.fsm.set("admin:user:balance")
        await ctx.fsm.set_data({"tg_id": tg_id})
        await ctx.show(
            f"💰 <b>Баланс пользователя</b> <code>{tg_id}</code>\n"
            f"Сейчас: <b>{fmt_money(int(user['balance_kop']))}</b>\n\n"
            "Отправьте сумму: <code>500</code> — начислить, <code>-200</code> — списать.",
            Keyboard().row(btn("❌ Отмена", f"ad:user:{tg_id}")),
        )
        return

    if action == "msg":
        await ctx.answer()
        await ctx.fsm.set("admin:user:msg")
        await ctx.fsm.set_data({"tg_id": tg_id})
        await ctx.show(
            f"✉️ <b>Сообщение пользователю</b> <code>{tg_id}</code>\n\nОтправьте текст сообщения.",
            Keyboard().row(btn("❌ Отмена", f"ad:user:{tg_id}")),
        )
        return

    await ctx.answer("Неизвестное действие", alert=True)


@router.message(AnyContent(), state="admin:user:balance")
async def user_balance_input(ctx) -> None:
    data = await ctx.fsm.data()
    tg_id = int(data.get("tg_id") or 0)
    raw = (ctx.text or "").strip().replace(" ", "")
    sign = 1
    if raw.startswith(("+", "-")):
        sign = -1 if raw[0] == "-" else 1
        raw = raw[1:]
    amount = parse_money(raw)
    if not amount:
        await ctx.reply("Не понял сумму. Пример: <code>500</code> или <code>-200</code>.")
        return
    delta = sign * amount
    balance = await ctx.repo.adjust_balance(tg_id, delta)
    await ctx.fsm.clear()
    await admin_log(ctx, "adjust_balance", f"{tg_id} {delta}")
    await notify_user(
        ctx.app,
        tg_id,
        f"💰 <b>Баланс изменён</b>\n"
        f"{'Начислено' if delta > 0 else 'Списано'}: {fmt_money(abs(delta))}\n"
        f"Текущий баланс: <b>{fmt_money(balance)}</b>",
    )
    await ctx.reply(
        f"✅ Баланс <code>{tg_id}</code> изменён на {fmt_money(delta)}.\n"
        f"Теперь: <b>{fmt_money(balance)}</b>",
        Keyboard().row(btn("👤 К пользователю", f"ad:user:{tg_id}"), btn("🏠 Панель", "ad:panel")),
    )


@router.message(AnyContent(), state="admin:user:msg")
async def user_message_input(ctx) -> None:
    data = await ctx.fsm.data()
    tg_id = int(data.get("tg_id") or 0)
    text = (ctx.text or "").strip()
    await ctx.fsm.clear()
    if len(text) < 2:
        await ctx.reply("Сообщение слишком короткое.")
        return
    sent = await notify_user(ctx.app, tg_id, f"💬 <b>Сообщение от администратора</b>\n\n{h(text)[:3500]}")
    await admin_log(ctx, "message_user", f"{tg_id}")
    await ctx.reply(
        "✅ Отправлено." if sent else "❌ Не удалось отправить (бот заблокирован).",
        Keyboard().row(btn("👤 К пользователю", f"ad:user:{tg_id}"), btn("🏠 Панель", "ad:panel")),
    )
