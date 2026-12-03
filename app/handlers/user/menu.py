"""Главное меню пользователя."""
from __future__ import annotations

from app.core.keyboards import Keyboard, btn
from app.texts import DEFAULT_WELCOME
from app.utils import fmt_money, h


def main_menu_keyboard(ctx) -> Keyboard:
    keyboard = Keyboard()
    message = ctx.message or (ctx.callback.message if ctx.callback else None)
    if ctx.config.mini_app_url and message and message.chat.type == "private":
        keyboard.row(btn("❄️ Открыть Baltika Market", web_app=ctx.config.mini_app_url))
    keyboard.row(btn("🛒 Купить аккаунты", "m:shop"))
    keyboard.row(btn("📦 Мои заказы", "m:orders"), btn("👤 Профиль", "m:profile"))
    keyboard.row(btn("💳 Пополнить баланс", "m:topup"))
    keyboard.row(btn("🎟 Промокод", "m:promo"), btn("💬 Поддержка", "m:support"))
    keyboard.row(btn("ℹ️ FAQ", "m:faq"))
    if ctx.is_admin:
        keyboard.row(btn("⚙️ Админ-панель", "ad:panel"))
    return keyboard


def main_menu_text(ctx) -> str:
    shop = h(ctx.settings.get("shop_name", "Baltika Market"))
    welcome = ctx.settings.get("welcome_text", "") or DEFAULT_WELCOME
    balance = fmt_money(int((ctx.user or {}).get("balance_kop") or 0))
    return f"👋 <b>{shop}</b>\n\n{welcome}\n\n💰 Ваш баланс: <b>{balance}</b>"


def back_to_menu_keyboard() -> Keyboard:
    return Keyboard().row(btn("⬅️ В меню", "m:main"))
