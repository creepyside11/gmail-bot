"""Команда /start, главное меню, FAQ, поддержка."""
from __future__ import annotations

import logging

from app.core.filters import AnyContent, Callback, CallbackExact, Command
from app.core.keyboards import Keyboard, btn
from app.core.router import Router
from app.handlers.user.menu import main_menu_keyboard, main_menu_text
from app.texts import FAQ_DEFAULT, HELP_TEXT, SUPPORT_TEXT
from app.utils import h

log = logging.getLogger(__name__)
router = Router("user-start")


async def send_main_menu(ctx) -> None:
    await ctx.fsm.clear()
    await ctx.reply(main_menu_text(ctx), main_menu_keyboard(ctx))


@router.message(Command("start"))
async def cmd_start(ctx) -> None:
    payload = ctx.command_args

    if ctx.message.chat.type == "private":
        if payload.startswith("product_") and payload[8:].isascii() and payload[8:].isdigit() and len(payload) <= 26:
            from app.handlers.user.shop import open_product

            await ctx.fsm.set(None)
            await open_product(ctx, int(payload[8:]))
            return
        if payload.startswith("order_") and payload[6:].isascii() and payload[6:].isdigit() and len(payload) <= 24:
            from app.handlers.user.orders import send_order_card

            await send_order_card(ctx, int(payload[6:]))
            return
        if payload == "support":
            await show_support(ctx)
            return

    if payload.startswith("ref") and payload[3:].isdigit():
        referrer_id = int(payload[3:])
        if referrer_id != ctx.user_id:
            added = await ctx.repo.set_referrer(ctx.user_id, referrer_id)
            if added:
                try:
                    await ctx.api.send_message(
                        referrer_id,
                        "🎉 <b>Новый реферал!</b>\n"
                        f"Пользователь {h(ctx.tg_user.first_name)} присоединился по вашей ссылке.\n"
                        f"Вы будете получать процент с его покупок.",
                    )
                except Exception:
                    log.debug("Не удалось уведомить реферера", exc_info=True)
    elif payload.startswith(("paid_", "fail_")) and payload.split("_", 1)[1].isdigit():
        order_id = int(payload.split("_", 1)[1])
        from app.handlers.user.orders import send_order_card

        await send_order_card(ctx, order_id)
        return

    await send_main_menu(ctx)


@router.message(Command("admin"), lambda ctx: not ctx.is_admin)
async def cmd_admin_denied(ctx) -> None:
    await ctx.reply("⛔️ Команда доступна только администраторам.")


@router.callback(Callback("ad:"), lambda ctx: not ctx.is_admin)
async def cb_admin_denied(ctx) -> None:
    await ctx.answer("⛔️ Доступ только для администраторов", alert=True)


@router.message(Command("help"))
async def cmd_help(ctx) -> None:
    keyboard = Keyboard().row(btn("⬅️ В меню", "m:main"))
    await ctx.reply(HELP_TEXT, keyboard)


@router.callback(Callback("m:main"))
async def cb_main(ctx) -> None:
    await ctx.answer()
    await ctx.fsm.clear()
    await ctx.show(main_menu_text(ctx), main_menu_keyboard(ctx))


@router.callback(CallbackExact("noop"))
async def cb_noop(ctx) -> None:
    await ctx.answer()


@router.callback(Callback("m:faq"))
async def cb_faq(ctx) -> None:
    await ctx.answer()
    text = ctx.settings.get("faq_text", "") or FAQ_DEFAULT
    keyboard = Keyboard().row(btn("⬅️ В меню", "m:main"))
    await ctx.show(f"❓ <b>Частые вопросы</b>\n\n{text}", keyboard)


@router.callback(Callback("m:support"))
async def cb_support(ctx) -> None:
    await ctx.answer()
    await show_support(ctx)


async def show_support(ctx) -> None:
    username = ctx.settings.get("support_username", "").lstrip("@")
    keyboard = Keyboard()
    if username:
        keyboard.row(btn("💬 Написать в поддержку", url=f"https://t.me/{username}"))
    else:
        keyboard.row(btn("✍️ Написать сообщение", "sup:write"))
    keyboard.row(btn("⬅️ В меню", "m:main"))
    text = SUPPORT_TEXT
    if username:
        text += f"\n\n👤 Поддержка: @{h(username)}"
    await ctx.show(text, keyboard)


@router.callback(Callback("sup:write"))
async def cb_support_write(ctx) -> None:
    await ctx.answer()
    await ctx.fsm.set("user:support")
    keyboard = Keyboard().row(btn("❌ Отмена", "m:main"))
    await ctx.show(
        "✍️ <b>Опишите проблему одним сообщением</b>\n\n"
        "Укажите номер заказа и что случилось — администратор ответит вам в этом чате.",
        keyboard,
    )


@router.message(AnyContent(), state="user:support")
async def support_message(ctx) -> None:
    from app.services.notify import notify_admins, user_tag

    text = (ctx.text or "").strip()
    await ctx.fsm.clear()
    if len(text) < 5:
        await ctx.reply("Сообщение слишком короткое. Напишите подробнее.", Keyboard().row(btn("⬅️ В меню", "m:main")))
        return
    await notify_admins(
        ctx.app,
        f"🆘 <b>Обращение в поддержку</b>\n"
        f"👤 {user_tag(ctx.user_id, (ctx.user or {}).get('username'))}\n\n"
        f"{h(text)[:3000]}",
        force=True,
    )
    await ctx.reply(
        "✅ Сообщение отправлено администратору. Ответ придёт в этот чат.",
        Keyboard().row(btn("⬅️ В меню", "m:main")),
    )
