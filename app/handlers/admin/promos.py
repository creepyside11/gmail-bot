"""Промокоды."""
from __future__ import annotations

import re

from app.core.filters import AnyContent, Callback, CallbackExact
from app.core.keyboards import Keyboard, btn
from app.core.router import Router
from app.handlers.admin.common import admin_log, cancel_keyboard
from app.utils import fmt_dt, fmt_money, h, parse_money

router = Router("admin-promos")

CODE_RE = re.compile(r"^[A-Z0-9_-]{3,24}$")


def promo_discount_text(promo: dict) -> str:
    if promo["kind"] == "percent":
        return f"−{promo['value']}%"
    return f"−{fmt_money(int(promo['value']))}"


async def promos_screen(ctx) -> tuple[str, Keyboard]:
    promos = await ctx.repo.list_promos()
    keyboard = Keyboard()
    lines = ["🎟 <b>Промокоды</b>", ""]
    if not promos:
        lines.append("Промокодов пока нет. Создайте код и поделитесь им с покупателями, например в канале.")
    for promo in promos:
        uses = f"{promo['uses']}/{promo['max_uses']}" if int(promo["max_uses"]) else f"{promo['uses']}/∞"
        state = "🟢 активен" if promo["is_active"] else "⚪️ выключен"
        expires = f" · до {fmt_dt(promo['expires_at'], '%d.%m.%Y')}" if promo.get("expires_at") else ""
        lines.append(
            f"• <code>{h(promo['code'])}</code> · {promo_discount_text(promo)} · "
            f"{uses} · {state}{expires}"
        )
        keyboard.row(
            btn(f"🔁 {promo['code']}", f"ad:promo:{promo['id']}:toggle"),
            btn(f"🗑 {promo['code']}", f"ad:promo:{promo['id']}:del"),
        )
    keyboard.row(btn("➕ Создать промокод", "ad:promo:add"))
    keyboard.row(btn("⬅️ Назад", "ad:panel"))
    return "\n".join(lines), keyboard


@router.callback(CallbackExact("ad:promos"))
async def cb_promos(ctx) -> None:
    await ctx.answer()
    text, keyboard = await promos_screen(ctx)
    await ctx.show(text, keyboard)


@router.callback(CallbackExact("ad:promo:add"))
async def cb_promo_add(ctx) -> None:
    await ctx.answer()
    await ctx.fsm.set("admin:promo:add")
    await ctx.fsm.set_data({"step": "code"})
    await ctx.show(
        "➕ <b>Новый промокод</b>\n\n"
        "Шаг 1 из 4. Отправьте код (латиница, цифры, 3–24 символа).\n"
        "Например: <code>SALE10</code>",
        cancel_keyboard("ad:promos"),
    )


@router.callback(Callback("ad:promo:kind:"))
async def cb_promo_kind(ctx) -> None:
    kind = (ctx.callback.data or "").split(":")[-1]
    if kind not in {"percent", "fixed"}:
        await ctx.answer("Неизвестный тип", alert=True)
        return
    data = await ctx.fsm.data()
    if data.get("step") != "kind":
        await ctx.answer("Начните создание промокода заново", alert=True)
        return
    await ctx.fsm.update(kind=kind, step="value")
    await ctx.answer()
    hint = (
        "Отправьте размер скидки в процентах (1–95), например <code>10</code>."
        if kind == "percent"
        else "Отправьте размер скидки в рублях, например <code>200</code>."
    )
    await ctx.show(
        f"✅ Тип: {'процент' if kind == 'percent' else 'фиксированная сумма'}\n\n"
        f"Шаг 3 из 4. {hint}",
        cancel_keyboard("ad:promos"),
    )


@router.callback(Callback("ad:promo:"))
async def cb_promo_action(ctx) -> None:
    parts = (ctx.callback.data or "").split(":")
    if len(parts) < 4 or not parts[2].isdigit():
        await ctx.answer("Некорректный запрос", alert=True)
        return
    promo_id = int(parts[2])
    action = parts[3]
    promo = await ctx.repo.get_promo_by_id(promo_id)
    if not promo:
        await ctx.answer("Промокод не найден", alert=True)
        return
    if action == "toggle":
        await ctx.repo.toggle_promo(promo_id, not promo["is_active"])
        await admin_log(ctx, "toggle_promo", f"#{promo_id}")
        await ctx.answer("Готово")
        text, keyboard = await promos_screen(ctx)
        await ctx.show(text, keyboard)
        return
    if action == "del":
        await ctx.repo.delete_promo(promo_id)
        await admin_log(ctx, "delete_promo", f"#{promo_id}")
        await ctx.answer("Удалён")
        text, keyboard = await promos_screen(ctx)
        await ctx.show(text, keyboard)
        return
    await ctx.answer("Неизвестное действие", alert=True)


@router.message(AnyContent(), state="admin:promo:add")
async def promo_add_step(ctx) -> None:
    data = await ctx.fsm.data()
    step = data.get("step")
    text = (ctx.text or "").strip()

    if step == "code":
        code = text.upper().replace(" ", "")
        if not CODE_RE.match(code):
            await ctx.reply("Код должен быть 3–24 символа: латиница, цифры, «_» или «-». Попробуйте ещё раз.")
            return
        if await ctx.repo.get_promo(code):
            await ctx.reply("Такой промокод уже существует. Придумайте другой.")
            return
        await ctx.fsm.update(code=code, step="kind")
        keyboard = Keyboard()
        keyboard.row(btn("📉 Процент", "ad:promo:kind:percent"), btn("💵 Фикс. сумма", "ad:promo:kind:fixed"))
        keyboard.row(btn("❌ Отмена", "ad:promos"))
        await ctx.reply(
            f"✅ Код: <code>{h(code)}</code>\n\n"
            "Шаг 2 из 4. Выберите тип скидки 👇",
            keyboard,
        )
        return

    if step == "value":
        kind = str(data.get("kind") or "percent")
        if kind == "percent":
            if not text.isdigit() or not (1 <= int(text) <= 95):
                await ctx.reply("Введите процент от 1 до 95.")
                return
            value = int(text)
        else:
            parsed = parse_money(text)
            if not parsed or parsed <= 0:
                await ctx.reply("Введите сумму в рублях, например <code>200</code>.")
                return
            value = parsed
        await ctx.fsm.update(value=value, step="uses")
        await ctx.reply(
            "Шаг 4 из 4. Сколько раз можно использовать промокод?\n"
            "Отправьте число или <code>0</code> — без ограничений.",
            cancel_keyboard("ad:promos"),
        )
        return

    if step == "uses":
        if not text.isdigit():
            await ctx.reply("Введите число (0 — без ограничений).")
            return
        max_uses = int(text)
        code = str(data.get("code") or "")
        kind = str(data.get("kind") or "percent")
        value = int(data.get("value") or 0)
        promo_id = await ctx.repo.create_promo(code, kind, value, max_uses=max_uses)
        await ctx.fsm.clear()
        await admin_log(ctx, "create_promo", f"#{promo_id} {kind} {value}")
        text_screen, keyboard = await promos_screen(ctx)
        await ctx.reply(
            f"✅ Промокод <code>{h(code)}</code> создан.\n\n" + text_screen, keyboard
        )
        return

    await ctx.fsm.clear()
    await ctx.reply("Сессия создания промокода сброшена.", Keyboard().row(btn("🎟 К промокодам", "ad:promos")))
