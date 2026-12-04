"""Приложение: инициализация, диспетчеризация обновлений, polling/webhook."""
from __future__ import annotations

import asyncio
import logging
import traceback
from collections import deque
from typing import Any

from app.core.api import TelegramAPI, TelegramError
from app.core.context import Context
from app.core.fsm import FSMContext, FSMStorage
from app.core.router import Router
from app.core.types import Update
from app.db.database import Database
from app.db.repo import Repo
from app.services.notify import notify_admins
from app.services.payments.manager import PaymentManager
from app.services.restock import restock_loop
from app.services.settings import Settings
from app.utils import now_ts

log = logging.getLogger(__name__)

ALLOWED_UPDATES = ["message", "callback_query"]


class Application:
    def __init__(self, config: Any, api: TelegramAPI | None = None) -> None:
        self.config = config
        self.api = api
        self.db = Database(config.db_path, database_url=config.database_url)
        self.repo = Repo(self.db)
        self.settings = Settings(self.repo)
        self.fsm = FSMStorage()
        self.router = Router()
        self.payments: PaymentManager | None = None
        self.bot_username: str = ""
        self.started_at = now_ts()
        self._stop = asyncio.Event()
        self._update_tasks: set[asyncio.Task] = set()
        self._locks: dict[int, asyncio.Lock] = {}
        self._seen: deque[int] = deque(maxlen=2000)
        self._seen_set: set[int] = set()
        self._error_times: dict[str, int] = {}
        self._semaphore = asyncio.Semaphore(8)
        self._background: list[asyncio.Task] = []
        self._ready = False

    # ------------------------------------------------------------------
    async def setup(self) -> None:
        await self.db.connect()
        await self.repo.seed_defaults()
        await self.settings.load()

        if self.api is None:
            self.api = TelegramAPI(self.config.bot_token, self.config.telegram_api_base)

        self.payments = PaymentManager(self)
        await self.payments.setup()

        try:
            me = await asyncio.wait_for(self.api.get_me(), timeout=10)
            self.bot_username = (me or {}).get("username") or ""
            log.info("Бот: @%s (id=%s)", self.bot_username, (me or {}).get("id"))
        except TelegramError as error:
            log.warning("Не удалось получить данные бота: %s", error)
        except asyncio.TimeoutError:
            log.warning("Telegram не ответил на getMe за 10 секунд")

        from app.handlers import setup_routers

        setup_routers(self)
        self._ready = True
        log.info("Приложение готово, обработчиков: %s", self.router.handlers_count)

    async def _configure_telegram_menu(self) -> None:
        if self.config.mini_app_url:
            try:
                await self.api.call("setChatMenuButton", menu_button={
                    "type": "web_app",
                    "text": "Магазин",
                    "web_app": {"url": self.config.mini_app_url},
                })
                log.info("Кнопка «Магазин» добавлена в меню Telegram")
            except TelegramError as error:
                log.warning("Не удалось установить кнопку магазина: %s", error)
        await self._register_commands()

    async def shutdown(self) -> None:
        self._stop.set()
        for task in self._background:
            task.cancel()
        for task in list(self._update_tasks):
            task.cancel()
        for task in self._background:
            try:
                await task
            except (asyncio.CancelledError, Exception):
                pass
        self._background.clear()
        if self.payments:
            await self.payments.close()
        if self.api:
            await self.api.close()
        await self.db.close()
        log.info("Приложение остановлено")

    # ------------------------------------------------------------------
    async def _register_commands(self) -> None:
        user_commands = [
            {"command": "start", "description": "Главное меню"},
            {"command": "shop", "description": "Каталог аккаунтов"},
            {"command": "orders", "description": "Мои заказы"},
            {"command": "profile", "description": "Профиль и баланс"},
            {"command": "help", "description": "Помощь"},
        ]
        admin_commands = user_commands + [
            {"command": "admin", "description": "Админ-панель"},
        ]
        try:
            await self.api.set_my_commands(user_commands)
            for admin_id in self.config.admin_ids:
                try:
                    await self.api.set_my_commands(
                        admin_commands, scope={"type": "chat", "chat_id": admin_id}
                    )
                except TelegramError as error:
                    log.debug("setMyCommands для %s: %s", admin_id, error)
        except TelegramError as error:
            log.warning("Не удалось установить команды: %s", error)

    # ------------------------------------------------------------------
    async def handle_update(self, raw: dict) -> None:
        update = Update.from_dict(raw or {})
        if not update.message and not update.callback_query:
            return

        update_id = int(update.update_id or 0)
        if update_id:
            if update_id in self._seen_set:
                return
            if len(self._seen) == self._seen.maxlen:
                self._seen_set.discard(self._seen[0])
            self._seen.append(update_id)
            self._seen_set.add(update_id)

        chat_id = (
            update.callback_query.message.chat.id
            if update.callback_query and update.callback_query.message
            else (update.message.chat.id if update.message else 0)
        )
        lock = self._locks.setdefault(chat_id, asyncio.Lock())
        async with lock:
            await self._dispatch(update)

    async def _dispatch(self, update: Update) -> None:
        tg_user = (
            update.callback_query.from_user
            if update.callback_query
            else (update.message.from_user if update.message else None)
        )
        if tg_user is None:
            return

        user = await self.repo.ensure_user(tg_user.id, tg_user.username, tg_user.first_name)
        fsm_state = self.fsm.get_state((tg_user.id, tg_user.id))
        ctx = Context(
            app=self,
            update=update,
            api=self.api,
            message=update.message,
            callback=update.callback_query,
            user=user,
            fsm=FSMContext(self.fsm, tg_user.id, tg_user.id),
            fsm_state=fsm_state,
            bot_username=self.bot_username,
        )

        try:
            if user.get("is_banned"):
                await self._reject_banned(ctx)
                return
            if self.settings.get_bool("maintenance") and not ctx.is_admin:
                await self._maintenance(ctx)
                return

            handler = self.router.match(ctx)
            if handler is None:
                handler = self._fallback
            await handler(ctx)
        except TelegramError as error:
            log.warning("Ошибка Telegram при обработке: %s", error)
            if error.code == 403:
                return
            await self._report_error(ctx, error)
        except asyncio.CancelledError:
            raise
        except Exception as error:  # noqa: BLE001
            log.error("Необработанная ошибка: %s\n%s", error, traceback.format_exc())
            await self._report_error(ctx, error)
        finally:
            if ctx.callback and not ctx.answered:
                await self.api.answer_callback_query(ctx.callback.id)

    async def _reject_banned(self, ctx: Context) -> None:
        text = "⛔️ Ваш доступ к магазину ограничен. Обратитесь в поддержку."
        if ctx.callback:
            await ctx.answer("Доступ ограничен", alert=True)
        else:
            await ctx.reply(text)

    async def _maintenance(self, ctx: Context) -> None:
        text = "🛠 <b>Технические работы</b>\nМагазин временно недоступен. Загляните чуть позже."
        if ctx.callback:
            await ctx.answer("Идут технические работы", alert=True)
            await ctx.show(text)
        else:
            await ctx.reply(text)

    async def _fallback(self, ctx: Context) -> None:
        from app.handlers.user.menu import main_menu_keyboard, main_menu_text

        if ctx.callback:
            await ctx.answer("Меню обновлено")
        await ctx.show(main_menu_text(ctx), main_menu_keyboard(ctx))

    async def _report_error(self, ctx: Context, error: Exception) -> None:
        key = f"{type(error).__name__}:{error}"[:200]
        now = now_ts()
        if now - self._error_times.get(key, 0) > 300:
            self._error_times[key] = now
            await notify_admins(
                self,
                "❗️ <b>Ошибка в боте</b>\n"
                f"<code>{traceback.format_exc()[-1200:]}</code>",
                force=True,
            )
        try:
            if ctx.callback:
                await ctx.answer("Произошла ошибка, попробуйте ещё раз", alert=True)
            else:
                await ctx.reply("⚠️ Что-то пошло не так. Попробуйте ещё раз или напишите в поддержку.")
        except Exception:
            log.debug("Не удалось сообщить об ошибке", exc_info=True)

    # ------------------------------------------------------------------
    async def _guarded_handle(self, raw: dict) -> None:
        async with self._semaphore:
            try:
                await self.handle_update(raw)
            except asyncio.CancelledError:
                raise
            except Exception:
                log.exception("Сбой обработки обновления")

    async def poll(self) -> None:
        offset = 0
        log.info("Запущен polling")
        while not self._stop.is_set():
            try:
                updates = await self.api.get_updates(
                    offset=offset, timeout=25, allowed_updates=ALLOWED_UPDATES
                )
            except asyncio.CancelledError:
                raise
            except TelegramError as error:
                if error.code in (401, 404):
                    log.critical("Неверный BOT_TOKEN или бот удалён: %s", error)
                    raise SystemExit(1)
                log.warning("getUpdates: %s", error)
                await asyncio.sleep(3)
                continue
            except Exception:
                log.exception("Сбой getUpdates")
                await asyncio.sleep(3)
                continue

            for raw in updates or []:
                offset = max(offset, int(raw.get("update_id", 0)) + 1)
                task = asyncio.create_task(self._guarded_handle(raw))
                self._update_tasks.add(task)
                task.add_done_callback(self._update_tasks.discard)

    async def _fsm_gc_loop(self) -> None:
        while not self._stop.is_set():
            try:
                await asyncio.wait_for(self._stop.wait(), timeout=600)
            except asyncio.TimeoutError:
                removed = self.fsm.gc()
                if removed:
                    log.debug("FSM: очищено %s записей", removed)

    def start_background(self) -> None:
        if self.payments:
            self.payments.start()
        self._background.append(asyncio.create_task(self._configure_telegram_menu(), name="telegram-menu"))
        self._background.append(asyncio.create_task(restock_loop(self), name="restock"))
        self._background.append(asyncio.create_task(self._fsm_gc_loop(), name="fsm-gc"))

    async def run_polling(self) -> None:
        from app.webhook import WebhookServer

        server = WebhookServer(self, telegram_webhook=False) if self.config.mini_app_url else None
        try:
            await self.setup()
            if server:
                await server.start()
            try:
                await asyncio.wait_for(self.api.delete_webhook(drop_pending_updates=False), timeout=10)
            except TelegramError as error:
                log.warning("deleteWebhook: %s", error)
            except asyncio.TimeoutError:
                log.warning("Telegram не ответил на deleteWebhook за 10 секунд")
            self.start_background()
            await self.poll()
        finally:
            if server:
                await server.stop()
            await self.shutdown()

    async def run_webhook(self) -> None:
        from app.webhook import WebhookServer

        server = WebhookServer(self)
        try:
            await self.setup()
            await server.start()
            self.start_background()
            await self._stop.wait()
        finally:
            await server.stop()
            await self.shutdown()

    def request_stop(self) -> None:
        self._stop.set()
