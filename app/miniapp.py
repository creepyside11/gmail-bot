"""Публичная витрина и приватные данные покупателя Telegram."""
from __future__ import annotations

import hashlib
import hmac
import json
from pathlib import Path
from urllib.parse import parse_qsl

from aiohttp import web

from app.handlers.user.orders import STATUS_LABELS
from app.services.restock import RestockError, set_subscription
from app.utils import now_ts

WEB_ROOT = Path(__file__).with_name("web")
INIT_DATA_AGE = 24 * 60 * 60
PRODUCT_ART = {"gmail-fresh": "mail", "gmail-aged": "shield", "gmail-usa": "gift"}
NO_STORE = {"Cache-Control": "no-store"}


def telegram_user(init_data: str, token: str) -> dict | None:
    try:
        pairs = parse_qsl(init_data, strict_parsing=True, max_num_fields=24)
        fields = dict(pairs)
        if len(pairs) != len(fields):
            return None
        received = fields.pop("hash")
        check = "\n".join(f"{key}={value}" for key, value in sorted(fields.items()))
        secret = hmac.digest(b"WebAppData", token.encode(), hashlib.sha256)
        expected = hmac.digest(secret, check.encode(), hashlib.sha256).hex()
        if not hmac.compare_digest(received.encode(), expected.encode()):
            return None
        age = now_ts() - int(fields["auth_date"])
        if not -60 <= age <= INIT_DATA_AGE:
            return None
        user = json.loads(fields["user"])
        if isinstance(user, dict) and type(user.get("id")) is int and 0 < user["id"] < 2**52:
            return user
    except (ValueError, KeyError, TypeError):
        return None
    return None


class MiniApp:
    def __init__(self, app) -> None:
        self.app = app

    def register(self, router: web.UrlDispatcher) -> None:
        router.add_get("/", self.index)
        router.add_get("/miniapp", self.index)
        router.add_get("/miniapp/", self.index)
        router.add_get("/miniapp/api/catalog", self.catalog)
        router.add_get("/miniapp/api/account", self.account)
        router.add_post("/miniapp/api/promo", self.promo)
        router.add_post("/miniapp/api/restock", self.restock)
        router.add_static("/miniapp/assets/", WEB_ROOT / "assets")

    async def index(self, request: web.Request) -> web.StreamResponse:
        return web.FileResponse(WEB_ROOT / "index.html", headers={"Cache-Control": "no-cache"})

    async def catalog(self, request: web.Request) -> web.Response:
        settings = self.app.settings
        maintenance = settings.get_bool("maintenance")
        products = await self.app.repo.list_products(active_only=True) if not maintenance else []
        return web.json_response({
            "shop_name": settings.get("shop_name", "Baltika Market"),
            "bot_username": self.app.bot_username,
            "support_username": settings.get("support_username", "").strip().lstrip("@"),
            "maintenance": maintenance,
            "promo_enabled": settings.get_bool("promo_enabled", True),
            "products": [
                {
                    "id": entry["id"],
                    "title": entry["title"],
                    "description": entry["description"],
                    "warranty": entry["warranty"],
                    "price_kop": entry["price_kop"],
                    "stock": entry["stock_available"],
                    "art": PRODUCT_ART.get(entry["code"], "mail" if "gmail" in entry["title"].casefold() else "generic"),
                }
                for entry in products
            ],
        }, headers=NO_STORE)

    async def _customer(self, request: web.Request) -> dict:
        signed_user = telegram_user(request.headers.get("X-Telegram-Init-Data", ""), self.app.config.bot_token)
        if signed_user is None:
            raise web.HTTPUnauthorized(
                text=json.dumps({"error": "Откройте магазин из меню бота или перезапустите Mini App."}),
                content_type="application/json", headers=NO_STORE,
            )
        user = await self.app.repo.get_user(signed_user["id"]) or {}
        if user.get("is_banned"):
            raise web.HTTPForbidden(
                text=json.dumps({"error": "Доступ к аккаунту магазина ограничен."}),
                content_type="application/json", headers=NO_STORE,
            )
        return signed_user

    @staticmethod
    async def _body(request: web.Request) -> dict:
        try:
            value = await request.json()
            if isinstance(value, dict):
                return value
        except ValueError:
            pass
        raise web.HTTPBadRequest(
            text=json.dumps({"error": "Проверьте данные запроса."}),
            content_type="application/json", headers=NO_STORE,
        )

    async def promo(self, request: web.Request) -> web.Response:
        user = await self._customer(request)
        body = await self._body(request)
        code = body.get("code")
        repo = self.app.repo
        if code == "":
            await repo.select_promo(user["id"], None)
            return web.json_response({"applied": False}, headers=NO_STORE)
        if not isinstance(code, str) or not 3 <= len(code.strip()) <= 24:
            return web.json_response({"error": "Введите промокод из 3–24 символов."}, status=400, headers=NO_STORE)
        if not self.app.settings.get_bool("promo_enabled", True):
            return web.json_response({"error": "Ввод промокодов отключён."}, status=409, headers=NO_STORE)
        promo, error = await repo.validate_promo(code, user["id"])
        if error or not promo:
            return web.json_response({"error": "Промокод недоступен."}, status=409, headers=NO_STORE)
        await repo.ensure_user(user["id"], user.get("username"), user.get("first_name"))
        await repo.select_promo(user["id"], promo["id"])
        return web.json_response({"applied": True}, headers=NO_STORE)

    async def restock(self, request: web.Request) -> web.Response:
        user = await self._customer(request)
        body = await self._body(request)
        product_id, enabled = body.get("product_id"), body.get("enabled")
        if type(product_id) is not int or not 0 < product_id < 2**63 or type(enabled) is not bool:
            return web.json_response({"error": "Проверьте параметры подписки."}, status=400, headers=NO_STORE)
        if enabled:
            await self.app.repo.ensure_user(user["id"], user.get("username"), user.get("first_name"))
        try:
            await set_subscription(self.app, user["id"], product_id, enabled)
        except RestockError as error:
            return web.json_response({"error": str(error)}, status=409, headers=NO_STORE)
        return web.json_response({"subscribed": enabled}, headers=NO_STORE)

    async def account(self, request: web.Request) -> web.Response:
        signed_user = await self._customer(request)

        tg_id = signed_user["id"]
        repo = self.app.repo
        user = await repo.get_user(tg_id) or {}
        orders = await repo.list_user_orders(tg_id, limit=20)
        subscriptions = await repo.db.fetchall(
            "SELECT product_id FROM restock_subscriptions WHERE user_id = ?", (tg_id,)
        )
        return web.json_response({
            "name": signed_user.get("first_name") or "Покупатель",
            "username": signed_user.get("username") or "",
            "photo_url": signed_user.get("photo_url") or "",
            "balance_kop": user.get("balance_kop", 0),
            "total_orders": await repo.count_user_orders(tg_id),
            "promo_applied": bool(await repo.selected_promo(tg_id)),
            "restock_subscriptions": [row["product_id"] for row in subscriptions],
            "orders": [
                {
                    "id": order["id"],
                    "title": order["product_title"] or "Товар",
                    "qty": order["qty"],
                    "created_at": order["created_at"],
                    "total_kop": order["total_kop"],
                    "status": order["status"],
                    "status_label": STATUS_LABELS.get(order["status"], ("", order["status"]))[1],
                }
                for order in orders
            ],
        }, headers=NO_STORE)
