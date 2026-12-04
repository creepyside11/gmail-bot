"""Профиль, баланс, пополнение, промокоды."""
from __future__ import annotations

import logging

from app.core.filters import AnyContent, Callback, Command
from app.core.keyboards import Keyboard, btn
from app.core.router import Router
from app.services.orders import method_label
from app.texts import TOPUP_TEXT
from app.utils import fmt_money, h, now_ts, parse_money

log = logging.getLogger(__name__)
router = Router("user-profile")

TOPUP_PRESETS = (10000, 30000, 50000, 100000, 300000)
MAX_TOPUP_KOP = 100000_00


async def profile_text(ctx) -> str:
    user = ctx.user or {}
    balance = fmt_money(int(user.get("balance_kop") or 0))
    stats = await ctx.repo.user_stats(ctx.user_id)
    referrals = await ctx.repo.count_referrals(ctx.user_id)
    ref_earned = fmt_money(int(user.get("ref_earned_kop") or 0))
    promo_selected = ctx.chat_id == ctx.user_id and bool(await ctx.repo.selected_promo(ctx.user_id))
    link = f"https://t.me/{ctx.bot_username}?start=ref{ctx.user_id}" if ctx.bot_username else "—"

    lines = [
        "👤 <b>Профиль</b>",
        "",
        f"🆔 ID: <code>{ctx.user_id}</code>",
        f"💰 Баланс: <b>{balance}</b>",
        f"🧾 Заказов: {int(stats.get('orders') or 0)} на {fmt_money(int(stats.get('spent') or 0))}",
        f"🎟 Промокод: {'применён' if promo_selected else '—'}",
        f"👥 Рефералов: {referrals} · заработано {ref_earned}",
        "",
        "🔗 <b>Ваша реферальная ссылка:</b>",
        f"<code>{h(link)}</code>",
        "",
        f"За каждого приглашённого — {ctx.settings.get_int('referral_percent', 10)}% с его покупок.",
    ]
    return "\n".join(lines)


def profile_keyboard(ctx) -> Keyboard:
    keyboard = Keyboard()
    keyboard.row(btn("💳 Пополнить баланс", "m:topup"))
    keyboard.row(btn("🎟 Ввести промокод", "promo:enter"), btn("📦 Мои заказы", "m:orders"))
    if ctx.bot_username:
        link = f"https://t.me/{ctx.bot_username}?start=ref{ctx.user_id}"
        share = f"https://t.me/share/url?url={link}&text=Gmail-аккаунты с автовыдачей"
        keyboard.row(btn("📤 Пригласить друга", url=share))
    keyboard.row(btn("⬅️ В меню", "m:main"))
    return keyboard


@router.message(Command("profile"))
async def cmd_profile(ctx) -> None:
    await ctx.reply(await profile_text(ctx), profile_keyboard(ctx))


@router.callback(Callback("m:profile"))
async def cb_profile(ctx) -> None:
    await ctx.answer()
    await ctx.show(await profile_text(ctx), profile_keyboard(ctx))


# ---------------------------------------------------------------- пополнение
async def topup_methods(ctx, amount_kop: int) -> tuple[str, Keyboard]:
    keyboard = Keyboard()
    for method in ctx.payments.available_methods():
        keyboard.row(btn(f"{method['emoji']} {method['title']}", f"tp:go:{amount_kop}:{method['code']}"))
    keyboard.row(btn("⬅️ Назад", "m:topup"))
    text = (
        f"💳 <b>Пополнение на {fmt_money(amount_kop)}</b>\n\n"
        "Выберите способ оплаты. Средства зачислятся автоматически."
    )
    return text, keyboard


def topup_screen(ctx, order: dict) -> tuple[str, Keyboard]:
    keyboard = Keyboard()
    if order.get("pay_url"):
        keyboard.row(btn("💳 Перейти к оплате", url=order["pay_url"]))
    if ctx.payments.mock:
        keyboard.row(btn("🧪 Подтвердить демо-оплату", f"ord:mock:{order['id']}"))
    keyboard.row(btn("✅ Проверить оплату", f"ord:check:{order['id']}"))
    keyboard.row(btn("❌ Отменить", f"ord:cancel:{order['id']}"))
    keyboard.row(btn("⬅️ В меню", "m:main"))
    ttl = max(1, int((order.get("expires_at") or now_ts()) - now_ts()) // 60)
    text = (
        f"💳 <b>Пополнение #{order['id']}</b>\n\n"
        f"💰 Сумма: <b>{fmt_money(int(order['total_kop']))}</b>\n"
        f"💳 Способ: {method_label(order.get('method'))}\n"
        f"⏳ Счёт действует ещё ~{ttl} мин.\n\n"
        "После оплаты баланс пополнится автоматически."
    )
    return text, keyboard


@router.callback(Callback("m:topup"))
async def cb_topup(ctx) -> None:
    if not ctx.settings.get_bool("topup_enabled", True):
        await ctx.answer("Пополнение временно недоступно", alert=True)
        return
    await ctx.answer()
    min_topup = ctx.settings.get_int("min_topup_kop", 10000)
    keyboard = Keyboard()
    presets = [amount for amount in TOPUP_PRESETS if amount >= min_topup]
    for pair in [presets[i : i + 2] for i in range(0, len(presets), 2)]:
        keyboard.row(*[btn(fmt_money(amount), f"tp:amt:{amount}") for amount in pair])
    keyboard.row(btn("✍️ Своя сумма", "tp:custom"))
    keyboard.row(btn("⬅️ В меню", "m:main"))
    text = TOPUP_TEXT + f"\n\nМинимальная сумма: <b>{fmt_money(min_topup)}</b>"
    await ctx.show(text, keyboard)


@router.callback(Callback("tp:amt:"))
async def cb_topup_amount(ctx) -> None:
    parts = (ctx.callback.data or "").split(":")
    if len(parts) < 3 or not parts[2].isdigit():
        await ctx.answer("Некорректная сумма", alert=True)
        return
    amount = int(parts[2])
    min_topup = ctx.settings.get_int("min_topup_kop", 10000)
    if amount < min_topup:
        await ctx.answer(f"Минимальная сумма — {fmt_money(min_topup)}", alert=True)
        return
    await ctx.answer()
    text, keyboard = await topup_methods(ctx, amount)
    await ctx.show(text, keyboard)


@router.callback(Callback("tp:custom"))
async def cb_topup_custom(ctx) -> None:
    await ctx.answer()
    await ctx.fsm.set("user:topup_amount")
    min_topup = ctx.settings.get_int("min_topup_kop", 10000)
    await ctx.show(
        f"✍️ <b>Введите сумму пополнения</b>\n\n"
        f"Минимум: {fmt_money(min_topup)}\n"
        f"Например: <code>500</code> или <code>1490,50</code>",
        Keyboard().row(btn("❌ Отмена", "m:topup")),
    )


@router.message(AnyContent(), state="user:topup_amount")
async def topup_amount_input(ctx) -> None:
    min_topup = ctx.settings.get_int("min_topup_kop", 10000)
    amount = parse_money(ctx.text or "")
    if amount is None:
        await ctx.reply("Не понял сумму. Введите число, например <code>500</code>.")
        return
    if amount < min_topup:
        await ctx.reply(f"Минимальная сумма — {fmt_money(min_topup)}. Введите сумму ещё раз.")
        return
    if amount > MAX_TOPUP_KOP:
        await ctx.reply(f"Максимум за один платёж — {fmt_money(MAX_TOPUP_KOP)}.")
        return
    await ctx.fsm.clear()
    text, keyboard = await topup_methods(ctx, amount)
    await ctx.reply(text, keyboard)


@router.callback(Callback("tp:go:"))
async def cb_topup_go(ctx) -> None:
    parts = (ctx.callback.data or "").split(":")
    if len(parts) < 4 or not parts[2].isdigit():
        await ctx.answer("Некорректный запрос", alert=True)
        return
    amount = int(parts[2])
    method = parts[3]
    if method not in {m["code"] for m in ctx.payments.available_methods()}:
        await ctx.answer("Способ оплаты недоступен", alert=True)
        return
    if amount < ctx.settings.get_int("min_topup_kop", 10000) or amount > MAX_TOPUP_KOP:
        await ctx.answer("Некорректная сумма", alert=True)
        return

    await ctx.answer("Создаю счёт…")
    ttl = max(5, ctx.settings.get_int("order_ttl_minutes", 20))
    order = await ctx.repo.create_order(
        ctx.user_id,
        kind="topup",
        qty=0,
        total_kop=amount,
        method=method,
        expires_at=now_ts() + ttl * 60,
    )
    try:
        await ctx.payments.create_for_order(order, ctx.user)
    except Exception as error:
        log.warning("Ошибка создания счёта на пополнение: %s", error)
        await ctx.repo.set_order_status(int(order["id"]), "canceled", "ошибка платежа")
        await ctx.answer("Платёжная система недоступна, попробуйте позже", alert=True)
        return
    order = await ctx.repo.get_order(int(order["id"])) or order
    text, keyboard = topup_screen(ctx, order)
    await ctx.show(text, keyboard)


# ---------------------------------------------------------------- промокоды
@router.callback(Callback("m:promo"))
async def cb_promo(ctx) -> None:
    if ctx.chat_id != ctx.user_id:
        await ctx.answer("Введите промокод в личном чате с ботом.", alert=True)
        return
    if not ctx.settings.get_bool("promo_enabled", True):
        await ctx.answer("Промокоды отключены", alert=True)
        return
    await ctx.answer()
    current = await ctx.repo.selected_promo(ctx.user_id)
    keyboard = Keyboard()
    if current:
        keyboard.row(btn("🗑 Убрать промокод", "promo:clear"))
    keyboard.row(btn("⬅️ В меню", "m:main"))
    text = "🎟 <b>Промокод</b>\n\n"
    if current:
        text += "Промокод уже применён.\n\n"
    text += "Отправьте промокод одним сообщением — скидка применится к следующему заказу."
    await ctx.fsm.set("user:promo")
    await ctx.show(text, keyboard)


@router.callback(Callback("promo:enter"))
async def cb_promo_enter(ctx) -> None:
    if ctx.chat_id != ctx.user_id:
        await ctx.answer("Введите промокод в личном чате с ботом.", alert=True)
        return
    if not ctx.settings.get_bool("promo_enabled", True):
        await ctx.answer("Промокоды отключены", alert=True)
        return
    await ctx.answer()
    await ctx.fsm.set("user:promo")
    await ctx.show(
        "🎟 <b>Введите промокод</b>\n\nОтправьте код одним сообщением.",
        Keyboard().row(btn("⬅️ Отмена", "m:main")),
    )


@router.message(AnyContent(), state="user:promo")
async def promo_input(ctx) -> None:
    if ctx.chat_id != ctx.user_id:
        return
    code = (ctx.text or "").strip()
    await ctx.fsm.clear()
    if not code:
        await ctx.reply("Пустой промокод. Попробуйте снова.", Keyboard().row(btn("⬅️ В меню", "m:main")))
        return
    promo, error = await ctx.repo.validate_promo(code, ctx.user_id)
    if error or not promo:
        await ctx.reply(
            f"❌ {h(error or 'Промокод не подошёл')}",
            Keyboard().row(btn("🎟 Попробовать снова", "promo:enter"), btn("⬅️ В меню", "m:main")),
        )
        return
    await ctx.repo.select_promo(ctx.user_id, promo["id"])
    discount_text = (
        f"−{promo['value']}%" if promo["kind"] == "percent" else f"−{fmt_money(int(promo['value']))}"
    )
    await ctx.reply(
        f"✅ Промокод применён: {discount_text}\n"
        "Скидка применится при оформлении заказа.",
        Keyboard().row(btn("🛒 В каталог", "m:shop"), btn("⬅️ В меню", "m:main")),
    )


@router.callback(Callback("promo:clear"))
async def cb_promo_clear(ctx) -> None:
    if ctx.chat_id != ctx.user_id:
        await ctx.answer("Откройте личный чат с ботом.", alert=True)
        return
    await ctx.repo.select_promo(ctx.user_id, None)
    await ctx.answer("Промокод убран")
    await ctx.show(await profile_text(ctx), profile_keyboard(ctx))
