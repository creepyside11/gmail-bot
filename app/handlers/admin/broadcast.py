"""Рассылка сообщений пользователям."""
from __future__ import annotations

import asyncio
import logging

from app.core.api import TelegramError
from app.core.filters import AnyContent, CallbackExact
from app.core.keyboards import Keyboard, btn
from app.core.router import Router
from app.handlers.admin.common import admin_log, cancel_keyboard

log = logging.getLogger(__name__)
router = Router("admin-broadcast")


@router.callback(CallbackExact("ad:broadcast"))
async def cb_broadcast(ctx) -> None:
    await ctx.answer()
    await ctx.fsm.set("admin:broadcast")
    await ctx.fsm.set_data({})
    total = await ctx.repo.count_users()
    await ctx.show(
        "📣 <b>Рассылка</b>\n\n"
        f"Получателей: <b>{total}</b> (только незабаненные).\n\n"
        "Отправьте текст сообщения. Поддерживается HTML: "
        "<code>&lt;b&gt;</code>, <code>&lt;i&gt;</code>, <code>&lt;a href=…&gt;</code>.\n\n"
        "После отправки вы увидите предпросмотр и подтверждение.",
        cancel_keyboard("ad:panel"),
    )


@router.message(AnyContent(), state="admin:broadcast")
async def broadcast_preview(ctx) -> None:
    text = (ctx.text or "").strip()
    if len(text) < 3:
        await ctx.reply("Слишком короткое сообщение. Напишите текст ещё раз.")
        return
    await ctx.fsm.update(bc_text=text)
    total = await ctx.repo.count_users()
    keyboard = Keyboard()
    keyboard.row(btn("🚀 Отправить всем", "ad:bc:send"))
    keyboard.row(btn("❌ Отмена", "ad:bc:cancel"))
    await ctx.reply(
        "📣 <b>Предпросмотр</b>\n"
        f"Получателей: <b>{total}</b>\n\n"
        "—————\n"
        f"{text}\n"
        "—————",
        keyboard,
    )


@router.callback(CallbackExact("ad:bc:cancel"))
async def cb_broadcast_cancel(ctx) -> None:
    await ctx.fsm.clear()
    await ctx.answer("Отменено")
    await ctx.show("Рассылка отменена.", Keyboard().row(btn("⬅️ Панель", "ad:panel")))


@router.callback(CallbackExact("ad:bc:send"))
async def cb_broadcast_send(ctx) -> None:
    data = await ctx.fsm.data()
    text = str(data.get("bc_text") or "")
    if not text:
        await ctx.answer("Текст не найден, начните заново", alert=True)
        return
    await ctx.fsm.clear()
    await ctx.answer("Рассылка запущена")

    user_ids = await ctx.repo.all_user_ids()
    broadcast_id = await ctx.repo.create_broadcast(text)
    status_message = await ctx.reply(
        f"🚀 <b>Рассылка запущена</b>\n0 / {len(user_ids)}",
        Keyboard().row(btn("⬅️ Панель", "ad:panel")),
    )
    sent = 0
    failed = 0
    for index, user_id in enumerate(user_ids, start=1):
        try:
            await ctx.api.send_message(user_id, text)
            sent += 1
        except TelegramError as error:
            failed += 1
            if error.code == 429 and error.retry_after:
                await asyncio.sleep(min(int(error.retry_after), 30))
            elif error.code not in (400, 403):
                log.warning("Рассылка: ошибка для %s: %s", user_id, error)
        except Exception:
            failed += 1
        if index % 25 == 0:
            try:
                await ctx.api.edit_message_text(
                    ctx.chat_id,
                    status_message["message_id"],
                    f"🚀 <b>Рассылка</b>\n{index} / {len(user_ids)}\n"
                    f"✅ {sent} · ❌ {failed}",
                )
            except Exception:
                pass
        await asyncio.sleep(0.05)

    await ctx.repo.update_broadcast(broadcast_id, sent=sent, failed=failed, status="done")
    await admin_log(ctx, "broadcast", f"sent={sent} failed={failed}")
    try:
        await ctx.api.edit_message_text(
            ctx.chat_id,
            status_message["message_id"],
            f"✅ <b>Рассылка завершена</b>\n"
            f"Доставлено: {sent}\nНе доставлено: {failed}\nВсего: {len(user_ids)}",
        )
    except Exception:
        pass
