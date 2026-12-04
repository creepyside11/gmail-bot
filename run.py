#!/usr/bin/env python3
"""Точка входа: запуск Telegram-магазина Gmail-аккаунтов."""
from __future__ import annotations

import argparse
import asyncio
import logging
import signal
import sys
from logging.handlers import RotatingFileHandler

from app.core.app import Application
from config import load_config


def setup_logging(level: str, log_file) -> None:
    formatter = logging.Formatter(
        "%(asctime)s | %(levelname)-8s | %(name)s | %(message)s", datefmt="%Y-%m-%d %H:%M:%S"
    )
    root = logging.getLogger()
    root.setLevel(getattr(logging, level, logging.INFO))

    console = logging.StreamHandler(sys.stdout)
    console.setFormatter(formatter)
    root.addHandler(console)

    try:
        log_file.parent.mkdir(parents=True, exist_ok=True)
        file_handler = RotatingFileHandler(
            log_file, maxBytes=5 * 1024 * 1024, backupCount=3, encoding="utf-8"
        )
        file_handler.setFormatter(formatter)
        root.addHandler(file_handler)
    except OSError as error:
        root.warning("Логи пишутся в консоль: не удалось открыть файл журнала (%s)", type(error).__name__)

    logging.getLogger("aiohttp.access").setLevel(logging.WARNING)


def print_banner(config) -> None:
    print("=" * 60)
    print("  Telegram-магазин Gmail-аккаунтов")
    print("=" * 60)
    print(f"  Режим:        {config.mode}")
    print(f"  База:         {'PostgreSQL (DATABASE_URL)' if config.database_url else config.db_path}")
    print(f"  Админы:       {', '.join(map(str, config.admin_ids)) or 'не заданы'}")
    print(f"  Crypto Pay:   {'подключён' if config.has_crypto else 'нет ключей'}")
    print(f"  Platega:      {'подключён' if config.has_platega else 'нет ключей'}")
    if config.mock_payments:
        print("  ⚠️  ДЕМО-платежи включены (реальные деньги не списываются)")
    print("=" * 60, flush=True)


async def async_main(args) -> int:
    config = load_config()
    setup_logging(config.log_level, config.log_file)

    if args.check:
        print_banner(config)
        app = Application(config)
        await app.setup()
        stats = await app.repo.orders_stats()
        print(f"  Товаров:      {len(await app.repo.list_products())}")
        print(f"  На складе:    {await app.repo.total_available()}")
        print(f"  Заказов:      {stats.get('total', 0)}")
        print(f"  Пользователей:{await app.repo.count_users()}")
        await app.shutdown()
        print("✅ Конфигурация и база в порядке")
        return 0

    app = Application(config)
    loop = asyncio.get_running_loop()
    for sig in (signal.SIGINT, signal.SIGTERM):
        try:
            loop.add_signal_handler(sig, app.request_stop)
        except NotImplementedError:
            pass

    print_banner(config)
    if config.mode == "webhook":
        await app.run_webhook()
    else:
        await app.run_polling()
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description="Telegram-бот для продажи Gmail-аккаунтов")
    parser.add_argument("--webhook", action="store_true", help="запустить в режиме webhook")
    parser.add_argument("--polling", action="store_true", help="запустить в режиме polling")
    parser.add_argument("--check", action="store_true", help="проверить конфигурацию и выйти")
    args = parser.parse_args()

    if args.webhook:
        import os

        os.environ["BOT_MODE"] = "webhook"
    elif args.polling:
        import os

        os.environ["BOT_MODE"] = "polling"

    try:
        return asyncio.run(async_main(args))
    except KeyboardInterrupt:
        print("\nОстановлено пользователем")
        return 0


if __name__ == "__main__":
    sys.exit(main())
