"""Настройки магазина."""
from __future__ import annotations

import re

from app.core.filters import AnyContent, Callback, CallbackExact
from app.core.keyboards import Keyboard, btn
from app.core.router import Router
from app.handlers.admin.common import admin_log, cancel_keyboard
from app.services.settings import EDITABLE_SETTINGS
from app.utils import fmt_money, h, parse_money

router = Router("admin-settings")

SHORT_LABELS = {
    "shop_name": "🏷 Магазин",
    "support_username": "💬 Поддержка",
    "welcome_text": "👋 Приветствие",
    "faq_text": "❓ FAQ",
    "referral_percent": "👥 Реф. %",
    "min_topup_kop": "💰 Мин. пополнение",
    "order_ttl_minutes": "⏳ Время счёта",
    "usdt_rub_rate": "💱 Курс USDT",
    "low_stock_threshold": "📉 Порог склада",
    "payments_crypto": "🪙 Крипта",
    "payments_sbp": "🏦 СБП",
    "payments_card": "💳 Карта",
    "payments_balance": "💰 Баланс",
    "topup_enabled": "➕ Пополнение",
    "promo_enabled": "🎟 Промокоды",
    "mock_payments": "🧪 Демо-платежи",
    "notify_admins": "🔔 Уведомления",
    "auto_delivery": "⚡️ Автовыдача",
    "maintenance": "🛠 Обслуживание",
}

PROMPTS = {
    "text": "Отправьте новое значение.",
    "longtext": "Отправьте новый текст (можно в несколько строк).",
    "username": "Отправьте юзернейм поддержки без @, например <code>my_support</code>.",
    "int": "Отправьте целое число.",
    "money": "Отправьте сумму в рублях, например <code>100</code>.",
    "float": "Отправьте число, например <code>95.5</code>.",
}

USERNAME_RE = re.compile(r"^[A-Za-z][A-Za-z0-9_]{3,31}$")


def format_value(key: str, value: str) -> str:
    if key == "min_topup_kop":
        try:
            return fmt_money(int(value))
        except ValueError:
            return value
    if key in {"payments_crypto", "payments_sbp", "payments_card", "payments_balance",
               "topup_enabled", "promo_enabled", "mock_payments", "notify_admins",
               "auto_delivery", "maintenance"}:
        return "✅" if value in {"1", "true", "on"} else "❌"
    if key == "support_username":
        return f"@{value}" if value else "—"
    if key in {"welcome_text", "faq_text"}:
        return f"{len(value)} симв." if value else "по умолчанию"
    return value or "—"


async def settings_screen(ctx) -> tuple[str, Keyboard]:
    values = ctx.settings.all()
    keyboard = Keyboard()
    lines = ["⚙️ <b>Настройки</b>", ""]
    for key, title, kind in EDITABLE_SETTINGS:
        value = values.get(key, "")
        label = SHORT_LABELS.get(key, title)
        if kind == "bool":
            keyboard.row(btn(f"{label}: {format_value(key, value)}", f"ad:set:{key}"))
        else:
            lines.append(f"<b>{label}</b>: {h(format_value(key, value))}")
            keyboard.row(btn(label, f"ad:set:{key}"))
    lines += ["", "Нажмите на настройку, чтобы изменить."]
    keyboard.row(btn("⬅️ Назад", "ad:panel"))
    return "\n".join(lines), keyboard


@router.callback(CallbackExact("ad:settings"))
async def cb_settings(ctx) -> None:
    await ctx.answer()
    text, keyboard = await settings_screen(ctx)
    await ctx.show(text, keyboard)


@router.callback(Callback("ad:set:"))
async def cb_set(ctx) -> None:
    key = (ctx.callback.data or "").split(":", 2)[-1]
    meta = {item[0]: item for item in EDITABLE_SETTINGS}.get(key)
    if not meta:
        await ctx.answer("Неизвестная настройка", alert=True)
        return
    _, title, kind = meta

    if kind == "bool":
        current = ctx.settings.get_bool(key, False)
        await ctx.settings.set(key, "0" if current else "1")
        if ctx.payments:
            await ctx.payments.setup()
        await admin_log(ctx, "setting", f"{key} -> {not current}")
        await ctx.answer("Включено" if not current else "Выключено")
        text, keyboard = await settings_screen(ctx)
        await ctx.show(text, keyboard)
        return

    await ctx.answer()
    await ctx.fsm.set("admin:set")
    await ctx.fsm.set_data({"key": key})
    await ctx.show(
        f"⚙️ <b>{h(title)}</b>\n"
        f"Текущее значение: <code>{h(format_value(key, ctx.settings.get(key, '')))}</code>\n\n"
        f"{PROMPTS.get(kind, 'Отправьте новое значение.')}",
        cancel_keyboard("ad:settings"),
    )


@router.message(AnyContent(), state="admin:set")
async def settings_input(ctx) -> None:
    data = await ctx.fsm.data()
    key = str(data.get("key") or "")
    meta = {item[0]: item for item in EDITABLE_SETTINGS}.get(key)
    if not meta:
        await ctx.fsm.clear()
        await ctx.reply("Настройка не найдена.", Keyboard().row(btn("⚙️ Настройки", "ad:settings")))
        return
    _, title, kind = meta
    raw = (ctx.text or "").strip()

    if kind == "int":
        if not raw.isdigit():
            await ctx.reply("Нужно целое число. Попробуйте ещё раз.")
            return
        value = raw
    elif kind == "money":
        parsed = parse_money(raw)
        if not parsed or parsed < 0:
            await ctx.reply("Нужна сумма в рублях, например <code>100</code>.")
            return
        value = str(parsed)
    elif kind == "float":
        try:
            value = str(float(raw.replace(",", ".")))
        except ValueError:
            await ctx.reply("Нужно число, например <code>95.5</code>.")
            return
    elif kind == "username":
        cleaned = raw.lstrip("@")
        if cleaned and not USERNAME_RE.match(cleaned):
            await ctx.reply("Некорректный юзернейм. Пример: <code>my_support</code>")
            return
        value = cleaned
    else:
        limit = 3000 if kind == "longtext" else 300
        if len(raw) > limit:
            await ctx.reply(f"Слишком длинный текст (максимум {limit} символов).")
            return
        value = raw

    await ctx.settings.set(key, value)
    await ctx.fsm.clear()
    if ctx.payments:
        await ctx.payments.setup()
    await admin_log(ctx, "setting", f"{key} = {value[:60]}")
    text, keyboard = await settings_screen(ctx)
    await ctx.reply(
        f"✅ <b>{h(title)}</b> сохранено.\n\n" + text, keyboard
    )
