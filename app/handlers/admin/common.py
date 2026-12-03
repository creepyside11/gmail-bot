"""Общие элементы админки."""
from __future__ import annotations

import csv
import io
from typing import Any

from app.core.keyboards import Keyboard, btn
from app.utils import fmt_money


class AdminOnly:
    def __call__(self, ctx: Any) -> bool:
        return ctx.is_admin


ADMIN_ONLY = AdminOnly()


def panel_keyboard() -> Keyboard:
    keyboard = Keyboard()
    keyboard.row(btn("🛍 Товары", "ad:prod"), btn("🗃 Склад", "ad:stock"))
    keyboard.row(btn("🧾 Заказы", "ad:orders"), btn("👥 Пользователи", "ad:users"))
    keyboard.row(btn("🎟 Промокоды", "ad:promos"), btn("📣 Рассылка", "ad:broadcast"))
    keyboard.row(btn("⚙️ Настройки", "ad:settings"), btn("💳 Платежи", "ad:payments"))
    keyboard.row(btn("📈 Статистика", "ad:stats"), btn("📜 Логи", "ad:logs"))
    keyboard.row(btn("📤 Экспорт", "ad:export"), btn("🛡 Админы", "ad:admins"))
    keyboard.row(btn("🔄 Обновить", "ad:panel"))
    keyboard.row(btn("🏠 В меню бота", "m:main"))
    return keyboard


def nav_keyboard(back: str = "ad:panel", extra: list | None = None) -> Keyboard:
    keyboard = Keyboard()
    if extra:
        for row in extra:
            keyboard.row(*row)
    keyboard.row(btn("⬅️ Назад", back), btn("🏠 Панель", "ad:panel"))
    return keyboard


def cancel_keyboard(back: str = "ad:panel") -> Keyboard:
    return Keyboard().row(btn("❌ Отмена", back))


def csv_bytes(rows: list[dict], columns: list[tuple[str, str]]) -> bytes:
    """Формирует CSV с BOM для корректного открытия в Excel."""
    buffer = io.StringIO()
    writer = csv.writer(buffer, delimiter=";", lineterminator="\r\n")
    writer.writerow([title for _, title in columns])
    for row in rows:
        writer.writerow([row.get(key, "") for key, _ in columns])
    return ("\ufeff" + buffer.getvalue()).encode("utf-8")


async def admin_log(ctx: Any, action: str, details: str | None = None) -> None:
    try:
        await ctx.repo.log_admin(ctx.user_id, action, details)
    except Exception:
        pass


def dashboard_text(stats: dict, users: int, users_today: int, stock: int) -> str:
    revenue = int(stats.get("revenue") or 0)
    return (
        "📊 <b>Админ-панель</b>\n\n"
        f"👥 Пользователей: <b>{users}</b> (+{users_today} сегодня)\n"
        f"🧾 Заказов: <b>{int(stats.get('total') or 0)}</b> · "
        f"оплачено {int(stats.get('paid') or 0)} · "
        f"ждут {int(stats.get('pending') or 0)}\n"
        f"💵 Выручка: <b>{fmt_money(revenue)}</b> "
        f"(сегодня {fmt_money(int(stats.get('revenue_today') or 0))})\n"
        f"🧮 Средний чек: {fmt_money(int(stats.get('avg_check') or 0))}\n"
        f"📦 На складе: <b>{stock}</b> шт.\n\n"
        "Выберите раздел 👇"
    )
