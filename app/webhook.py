"""HTTP-сервер: вебхук Telegram и колбэки платёжных систем."""
from __future__ import annotations

import asyncio
import logging
from typing import Any

from aiohttp import web

from app.core.api import TelegramError
from app.utils import now_ts

log = logging.getLogger(__name__)


class WebhookServer:
    def __init__(self, app: Any, *, telegram_webhook: bool = True) -> None:
        self.app = app
        self.config = app.config
        self.telegram_webhook = telegram_webhook
        self.runner: web.AppRunner | None = None
        self.site: web.TCPSite | None = None
        self._tasks: set[asyncio.Task] = set()

    # ------------------------------------------------------------------
    def build_app(self) -> web.Application:
        server = web.Application()
        if self.telegram_webhook:
            path = "/" + self.config.webhook_path.strip("/")
            server.router.add_post(f"{path}/{{secret}}", self._telegram_webhook)
        server.router.add_post("/pay/crypto", self._crypto_callback)
        server.router.add_post("/pay/platega", self._platega_callback)
        server.router.add_get("/health", self._health)
        if self.config.mini_app_url:
            from app.miniapp import MiniApp

            MiniApp(self.app).register(server.router)
        else:
            server.router.add_get("/", self._health)
        return server

    async def start(self) -> None:
        server = self.build_app()
        self.runner = web.AppRunner(server, access_log=log)
        await self.runner.setup()
        self.site = web.TCPSite(self.runner, self.config.webhook_host, self.config.webhook_port)
        await self.site.start()
        log.info(
            "HTTP-сервер слушает %s:%s", self.config.webhook_host, self.config.webhook_port
        )

        if not self.telegram_webhook:
            return
        if self.config.webhook_base_url:
            try:
                await self.app.api.set_webhook(
                    self.config.webhook_url,
                    self.config.webhook_secret,
                    ["message", "callback_query"],
                )
                log.info("Вебхук Telegram установлен: %s", self.config.webhook_url)
            except TelegramError as error:
                log.error("Не удалось установить вебхук: %s", error)
        else:
            log.warning(
                "WEBHOOK_BASE_URL не задан — Telegram-вебхук не установлен. "
                "Колбэки платёжных систем всё равно принимаются."
            )

    async def stop(self) -> None:
        for task in list(self._tasks):
            task.cancel()
        self._tasks.clear()
        if self.runner is not None:
            await self.runner.cleanup()
            self.runner = None
        log.info("HTTP-сервер остановлен")

    # ------------------------------------------------------------------
    async def _telegram_webhook(self, request: web.Request) -> web.Response:
        secret = request.match_info.get("secret", "")
        if secret != self.config.webhook_secret:
            return web.Response(status=403, text="forbidden")
        token = request.headers.get("X-Telegram-Bot-Api-Secret-Token")
        if token and token != self.config.webhook_secret:
            return web.Response(status=403, text="forbidden")
        try:
            payload = await request.json()
        except Exception:
            return web.Response(status=400, text="bad request")
        task = asyncio.create_task(self.app.handle_update(payload))
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)
        return web.Response(status=200, text="ok")

    async def _crypto_callback(self, request: web.Request) -> web.Response:
        return await self._payment_callback(request, "crypto")

    async def _platega_callback(self, request: web.Request) -> web.Response:
        return await self._payment_callback(request, "sbp")

    async def _payment_callback(self, request: web.Request, code: str) -> web.Response:
        try:
            body = await request.json()
        except Exception:
            return web.json_response({"ok": False, "error": "bad json"}, status=400)
        headers = {key: value for key, value in request.headers.items()}
        status, payload = await self.app.payments.handle_webhook(code, headers, body)
        return web.json_response(payload, status=status)

    async def _health(self, request: web.Request) -> web.Response:
        try:
            pending = await self.app.repo.count_orders("pending")
            users = await self.app.repo.count_users()
        except Exception:
            pending, users = -1, -1
        return web.json_response(
            {
                "ok": True,
                "bot": self.app.bot_username,
                "uptime_sec": now_ts() - self.app.started_at,
                "users": users,
                "pending_orders": pending,
            }
        )
