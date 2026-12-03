"""Публичная витрина и приватные данные покупателя Telegram."""
from __future__ import annotations

import hashlib
import hmac
import json
from pathlib import Path
from urllib.parse import parse_qsl

from aiohttp import web

from app.handlers.user.orders import STATUS_LABELS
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

    async def account(self, request: web.Request) -> web.Response:
        signed_user = telegram_user(request.headers.get("X-Telegram-Init-Data", ""), self.app.config.bot_token)
        if signed_user is None:
            return web.json_response(
                {"error": "Откройте магазин из меню бота или перезапустите Mini App."},
                status=401,
                headers=NO_STORE,
            )

        tg_id = signed_user["id"]
        repo = self.app.repo
        user = await repo.get_user(tg_id) or {}
        if user.get("is_banned"):
            return web.json_response(
                {"error": "Доступ к аккаунту магазина ограничен."}, status=403, headers=NO_STORE
            )

        orders = await repo.list_user_orders(tg_id, limit=20)
        return web.json_response({
            "name": signed_user.get("first_name") or "Покупатель",
            "username": signed_user.get("username") or "",
            "photo_url": signed_user.get("photo_url") or "",
            "balance_kop": user.get("balance_kop", 0),
            "total_orders": await repo.count_user_orders(tg_id),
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
