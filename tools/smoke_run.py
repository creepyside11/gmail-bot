#!/usr/bin/env python3
"""Сквозная проверка бота без Telegram: локальный фейковый Bot API.

Запуск:  python3 tools/smoke_run.py
Скрипт поднимает HTTP-заглушку Telegram, прогоняет сценарий покупки и админки
и печатает результат. Реальные токены и сеть не нужны.
"""
from __future__ import annotations

import asyncio
import json
import os
import sys
import tempfile
from pathlib import Path

from aiohttp import web

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

PORT = 8099
queue: asyncio.Queue = asyncio.Queue()
sent: list[dict] = []


def ok(result):
    return web.json_response({"ok": True, "result": result})


async def get_me(request):
    return ok({"id": 42, "is_bot": True, "first_name": "Shop", "username": "smoke_shop_bot"})


async def get_updates(request):
    payload = await request.json()
    timeout = min(int(payload.get("timeout") or 1), 1)
    batch = []
    try:
        batch.append(await asyncio.wait_for(queue.get(), timeout=timeout))
    except asyncio.TimeoutError:
        pass
    while not queue.empty():
        batch.append(queue.get_nowait())
    return ok(batch)


async def send_message(request):
    data = await request.json()
    sent.append(data)
    return ok(
        {
            "message_id": len(sent),
            "date": 0,
            "chat": {"id": data.get("chat_id")},
            "text": data.get("text", ""),
        }
    )


async def generic(request):
    data = {}
    try:
        data = await request.json()
    except Exception:
        pass
    if request.match_info.get("method") == "editMessageText":
        sent.append({**data, "edit": True})
    return ok(True)


async def main() -> int:
    server_app = web.Application()
    server_app.router.add_post("/bot{token}/getMe", get_me)
    server_app.router.add_post("/bot{token}/getUpdates", get_updates)
    server_app.router.add_post("/bot{token}/sendMessage", send_message)
    server_app.router.add_post("/bot{token}/{method}", generic)
    runner = web.AppRunner(server_app)
    await runner.setup()
    site = web.TCPSite(runner, "127.0.0.1", PORT)
    await site.start()

    tmp = Path(tempfile.mkdtemp())
    os.environ.update(
        {
            "BOT_TOKEN": "123:SMOKE",
            "ADMIN_IDS": "1",
            "DB_PATH": str(tmp / "shop.db"),
            "DATABASE_URL": "",
            "MOCK_PAYMENTS": "1",
            "TELEGRAM_API_BASE": f"http://127.0.0.1:{PORT}",
            "PAYMENT_POLL_INTERVAL": "3600",
            "RESERVATION_CLEANUP_INTERVAL": "3600",
        }
    )

    from config import load_config
    from app.core.app import Application

    app = Application(load_config())
    await app.setup()
    await app.api.delete_webhook()
    app.start_background()
    poll_task = asyncio.create_task(app.poll())
    await asyncio.sleep(0.5)

    await app.repo.add_stock(1, ["smoke1@gmail.com:p1", "smoke2@gmail.com:p2", "smoke3@gmail.com:p3"])

    counter = 0

    async def message(user_id: int, text: str):
        nonlocal counter
        counter += 1
        await queue.put(
            {
                "update_id": counter,
                "message": {
                    "message_id": counter,
                    "date": 0,
                    "chat": {"id": user_id, "type": "private"},
                    "from": {"id": user_id, "is_bot": False, "first_name": "Смоук", "username": "smoke"},
                    "text": text,
                },
            }
        )
        await asyncio.sleep(0.35)

    async def callback(user_id: int, data: str):
        nonlocal counter
        counter += 1
        await queue.put(
            {
                "update_id": counter,
                "callback_query": {
                    "id": f"cb{counter}",
                    "from": {"id": user_id, "is_bot": False, "first_name": "Смоук", "username": "smoke"},
                    "data": data,
                    "message": {
                        "message_id": counter,
                        "date": 0,
                        "chat": {"id": user_id, "type": "private"},
                        "text": "…",
                    },
                },
            }
        )
        await asyncio.sleep(0.35)

    await message(100, "/start")
    await callback(100, "m:shop")
    await callback(100, "p:open:1")
    await callback(100, "q:1:2")
    await callback(100, "buy:1")
    await callback(100, "pay:1:crypto")

    orders = await app.repo.list_orders()
    order = orders[0]
    await callback(100, f"ord:mock:{order['id']}")

    fresh = await app.repo.get_order(order["id"])
    await message(1, "/admin")
    await callback(1, "ad:stats")
    await callback(1, "ad:stock:1")
    await callback(1, "ad:stock:1:add")
    await message(1, "new1@gmail.com:q1\nnew2@gmail.com:q2")

    print("\n" + "=" * 60)
    print("РЕЗУЛЬТАТ СМОУК-ТЕСТА")
    print("=" * 60)
    print(f"Заказ #{order['id']}: статус={fresh['status']}, сумма={fresh['total_kop'] / 100:.2f} ₽")
    print(f"Выдано аккаунтов: {len((fresh.get('credentials') or '').splitlines())}")
    print(f"Сообщений отправлено ботом: {len(sent)}")
    print(f"На складе товара #1: {await app.repo.available_count(1)}")
    print(f"Пользователей в базе: {await app.repo.count_users()}")

    checks = {
        "заказ выдан": fresh["status"] == "delivered",
        "данные в формате логин:пароль": "smoke1@gmail.com:p1" in (fresh.get("credentials") or ""),
        "склад пополнен через админку": await app.repo.available_count(1) == 3,
        "админка отвечает": any("Админ-панель" in (m.get("text") or "") for m in sent),
        "пользователь видит выдачу": any(
            "smoke1@gmail.com:p1" in (m.get("text") or "") for m in sent if m.get("chat_id") == 100
        ),
    }
    for name, passed in checks.items():
        print(f"  {'✅' if passed else '❌'} {name}")

    poll_task.cancel()
    try:
        await poll_task
    except asyncio.CancelledError:
        pass
    await app.shutdown()
    await runner.cleanup()
    return 0 if all(checks.values()) else 1


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
