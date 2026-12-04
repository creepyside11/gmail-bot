#!/usr/bin/env python3
"""Переносит данные прежнего магазина SQLite в пустую PostgreSQL."""
from __future__ import annotations

import argparse
import asyncio
import sqlite3
import sys
from contextlib import closing
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.db.database import Database, SCHEMA_VERSION  # noqa: E402
from config import _env  # noqa: E402

TABLES = (
    "users", "products", "orders", "stock_items", "promos", "promo_uses",
    "settings", "admin_logs", "broadcasts", "payments",
)
OPTIONAL_TABLES = ("selected_promos", "restock_subscriptions")


class MigrationError(Exception):
    pass


async def migrate(source: Path, database_url: str) -> dict[str, int]:
    if not database_url:
        raise MigrationError("Задайте DATABASE_URL для пустой базы PostgreSQL.")
    if not source.is_file():
        raise MigrationError("Файл SQLite не найден. Проверьте путь --sqlite.")

    db = Database(source, database_url=database_url)
    await db.connect()
    try:
        # Используем одну читающую транзакцию, включая данные из SQLite WAL.
        with closing(sqlite3.connect(source.resolve().as_uri() + "?mode=ro", uri=True)) as old:
            old.execute("BEGIN")
            version = old.execute("PRAGMA user_version").fetchone()[0]
            if version != SCHEMA_VERSION:
                raise MigrationError(f"Неподдерживаемая версия схемы SQLite: {version}.")
            sequences = dict(old.execute("SELECT name, seq FROM sqlite_sequence"))
            existing = {row[0] for row in old.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}
            tables = (*TABLES, *(name for name in OPTIONAL_TABLES if name in existing))
            counts = {}
            async with db.transaction():
                await db.execute("LOCK TABLE " + ", ".join((*TABLES, *OPTIONAL_TABLES)) + " IN ACCESS EXCLUSIVE MODE")
                for table in (*TABLES, *OPTIONAL_TABLES):
                    if await db.fetchval(f"SELECT EXISTS (SELECT 1 FROM {table})"):
                        raise MigrationError("Целевая база уже содержит данные магазина. Используйте пустую базу.")

                for table in tables:
                    cursor = old.execute(f"SELECT * FROM {table}")
                    columns = [column[0] for column in cursor.description]
                    quoted = ", ".join('"' + name.replace('"', '""') + '"' for name in columns)
                    params = ", ".join("?" for _ in columns)
                    sql = f"INSERT INTO {table} ({quoted}) VALUES ({params})"
                    count = 0
                    while rows := cursor.fetchmany(500):
                        await db.executemany(sql, rows)
                        count += len(rows)
                    counts[table] = count
                    if "id" in columns:
                        maximum = await db.fetchval(f"SELECT COALESCE(MAX(id), 0) FROM {table}")
                        next_id = max(int(sequences.get(table, 0)), int(maximum), 0) + 1
                        await db.execute(f"ALTER TABLE {table} ALTER COLUMN id RESTART WITH {next_id}")
            return counts
    finally:
        await db.close()


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--sqlite", type=Path, default=Path(_env("DB_PATH", "data/shop.db")))
    args = parser.parse_args()
    source = args.sqlite if args.sqlite.is_absolute() else ROOT / args.sqlite
    try:
        counts = asyncio.run(migrate(source, _env("DATABASE_URL")))
    except MigrationError as error:
        print(str(error), file=sys.stderr)
        return 1
    except Exception as error:
        print(
            f"Перенос прерван ({type(error).__name__}). Проверьте соединение и схему баз.",
            file=sys.stderr,
        )
        return 1
    summary = ", ".join(f"{table}={count}" for table, count in counts.items())
    print(f"Перенос завершён. Строки: {summary}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
