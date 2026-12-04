#!/usr/bin/env python3
"""Наполняет склад тестовыми аккаунтами (только для проверки работы бота).

    python3 tools/seed_demo.py --count 20
    python3 tools/seed_demo.py --count 5 --product 2
"""
from __future__ import annotations

import argparse
import asyncio
import random
import string
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.db.database import Database  # noqa: E402
from app.db.repo import Repo  # noqa: E402
from config import _env  # noqa: E402


def random_login() -> str:
    suffix = "".join(random.choices(string.ascii_lowercase + string.digits, k=8))
    return f"demo.{suffix}@gmail.com"


def random_password() -> str:
    return "".join(random.choices(string.ascii_letters + string.digits, k=10))


async def main() -> None:
    parser = argparse.ArgumentParser(description="Демо-аккаунты для склада")
    parser.add_argument("--db", help="явно выбрать локальный файл SQLite")
    parser.add_argument("--count", type=int, default=10, help="сколько аккаунтов на товар")
    parser.add_argument("--product", type=int, default=0, help="ID товара (0 — все)")
    args = parser.parse_args()

    db_path = Path(args.db or _env("DB_PATH", "data/shop.db"))
    if not db_path.is_absolute():
        db_path = ROOT / db_path

    db = Database(db_path, database_url="" if args.db else _env("DATABASE_URL"))
    await db.connect()
    repo = Repo(db)
    await repo.seed_defaults()

    products = await repo.list_products()
    if not products:
        print("Товаров нет — сначала создайте товар в админке.")
        await db.close()
        return

    if args.product:
        products = [p for p in products if int(p["id"]) == args.product]
        if not products:
            print(f"Товар #{args.product} не найден")
            await db.close()
            return

    for product in products:
        lines = [f"{random_login()}:{random_password()}" for _ in range(args.count)]
        added, duplicates = await repo.add_stock(int(product["id"]), lines)
        print(f"{product['emoji']} {product['title']}: добавлено {added}, дубликатов {len(duplicates)}")

    print("\nГотово. Запускайте бота: python3 run.py")
    await db.close()


if __name__ == "__main__":
    asyncio.run(main())
