"""Уведомления администраторам и пользователям."""
from __future__ import annotations

import logging
from typing import Any

from app.core.api import TelegramError
from app.utils import h

log = logging.getLogger(__name__)


async def admin_ids(app: Any) -> list[int]:
    ids = list(app.config.admin_ids)
    try:
        for row in await app.repo.list_admins():
            tg_id = int(row["tg_id"])
            if tg_id not in ids:
                ids.append(tg_id)
    except Exception:  # база может быть ещё не готова
        log.debug("Не удалось получить список админов", exc_info=True)
    return ids


async def notify_admins(app: Any, text: str, keyboard: Any = None, force: bool = False) -> int:
    """Отправляет сообщение всем админам. Возвращает количество доставок.

    force=True — критичные уведомления (ошибки, проблемы с выдачей), они приходят
    даже если в настройках отключены уведомления о продажах.
    """
    if not force and not app.settings.get_bool("notify_admins", True):
        return 0
    delivered = 0
    for tg_id in await admin_ids(app):
        try:
            await app.api.send_message(tg_id, text, keyboard=keyboard)
            delivered += 1
        except TelegramError as error:
            log.warning("Не смог уведомить админа %s: %s", tg_id, error)
        except Exception:
            log.exception("Ошибка уведомления админа %s", tg_id)
    return delivered


async def notify_user(app: Any, tg_id: int, text: str, keyboard: Any = None) -> bool:
    try:
        await app.api.send_message(tg_id, text, keyboard=keyboard)
        return True
    except TelegramError as error:
        log.info("Не смог отправить сообщение %s: %s", tg_id, error)
        return False


def user_tag(user_id: int, username: str | None = None) -> str:
    if username:
        return f"{h('@' + username)} (<code>{user_id}</code>)"
    return f"<code>{user_id}</code>"
