"""Конфигурация бота. Все значения читаются из переменных окружения / .env."""
from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path
from urllib.parse import urlsplit

BASE_DIR = Path(__file__).resolve().parent
DEFAULT_SHOP_DOMAIN = "baltikamarket.bothost.tech"

try:  # python-dotenv есть в зависимостях, но бот должен работать и без него
    from dotenv import load_dotenv

    load_dotenv(BASE_DIR / ".env")
except Exception:  # pragma: no cover
    pass


def _env(name: str, default: str = "") -> str:
    value = os.getenv(name)
    return default if value is None else value.strip()


def _env_int(name: str, default: int) -> int:
    try:
        return int(_env(name, str(default)))
    except ValueError:
        return default


def _env_bool(name: str, default: bool = False) -> bool:
    raw = _env(name, "1" if default else "0").lower()
    return raw in {"1", "true", "yes", "on", "да", "y"}


def _env_ids(name: str) -> tuple[int, ...]:
    raw = _env(name, "")
    ids: list[int] = []
    for chunk in raw.replace(";", ",").split(","):
        chunk = chunk.strip()
        if not chunk:
            continue
        try:
            ids.append(int(chunk))
        except ValueError:
            continue
    return tuple(dict.fromkeys(ids))


def _mini_app_url() -> str:
    hosted = bool(_env("BOT_ID") or _env("PORT"))
    fallback = DEFAULT_SHOP_DOMAIN if hosted else ""
    for candidate in (_env("MINI_APP_URL"), _env("DOMAIN"), fallback):
        if not candidate or any(char.isspace() for char in candidate):
            continue
        try:
            url = urlsplit(candidate if "://" in candidate else "https://" + candidate)
            if url.scheme in ("http", "https") and url.hostname and url.username is None:
                path = "/miniapp/" if url.path in ("", "/") else url.path
                return url._replace(scheme="https", path=path).geturl()
        except ValueError:
            continue
    return ""


@dataclass(frozen=True)
class Config:
    """Иммутабельный снимок настроек окружения."""

    bot_token: str
    admin_ids: tuple[int, ...] = ()
    db_path: Path = BASE_DIR / "data" / "shop.db"
    database_url: str = field(default="", repr=False)
    log_level: str = "INFO"
    log_file: Path = BASE_DIR / "data" / "bot.log"

    # Режим работы: polling (по умолчанию) или webhook
    mode: str = "polling"
    webhook_base_url: str = ""
    webhook_path: str = "/tg"
    webhook_secret: str = "change-me"
    webhook_host: str = "0.0.0.0"
    webhook_port: int = 8080
    mini_app_url: str = ""

    # Telegram Bot API (можно подменить на локальный сервер Bot API)
    telegram_api_base: str = "https://api.telegram.org"

    # Crypto Pay API (@CryptoBot)
    crypto_token: str = ""
    crypto_api_base: str = "https://pay.crypt.bot/api"
    crypto_currency_type: str = "fiat"  # fiat | crypto
    crypto_fiat: str = "RUB"
    crypto_asset: str = "USDT"
    crypto_rub_rate: float = 0.0  # если 0 — берётся из настроек админки

    # Platega (СБП / карты)
    platega_merchant_id: str = ""
    platega_secret: str = ""
    platega_api_base: str = "https://api.payplatform.cc"

    # Куда возвращать пользователя после оплаты (если пусто — ссылка на бота)
    payment_return_url: str = ""
    payment_failed_url: str = ""

    # Демо-режим: платежи подтверждаются без реального провайдера
    mock_payments: bool = False

    # Периодичность опроса статусов платежей и истечения брони, сек
    payment_poll_interval: int = 6
    reservation_cleanup_interval: int = 45

    extra: dict = field(default_factory=dict)

    # --- удобные производные свойства ---
    @property
    def has_crypto(self) -> bool:
        return bool(self.crypto_token)

    @property
    def has_platega(self) -> bool:
        return bool(self.platega_merchant_id and self.platega_secret)

    @property
    def webhook_url(self) -> str:
        base = self.webhook_base_url.rstrip("/")
        path = "/" + self.webhook_path.strip("/")
        return f"{base}{path}/{self.webhook_secret}"


def load_config() -> Config:
    """Собирает конфиг из окружения и валидирует обязательные поля."""
    db_path = Path(_env("DB_PATH", str(BASE_DIR / "data" / "shop.db")))
    if not db_path.is_absolute():
        db_path = BASE_DIR / db_path

    log_file = Path(_env("LOG_FILE", str(BASE_DIR / "data" / "bot.log")))
    if not log_file.is_absolute():
        log_file = BASE_DIR / log_file

    mode = _env("BOT_MODE", "polling").lower()
    if mode not in {"polling", "webhook"}:
        mode = "polling"

    mini_app_url = _mini_app_url()
    default_port = 3000 if mini_app_url else 8080
    cfg = Config(
        bot_token=_env("BOT_TOKEN"),
        admin_ids=_env_ids("ADMIN_IDS"),
        db_path=db_path,
        database_url=_env("DATABASE_URL"),
        log_level=_env("LOG_LEVEL", "INFO").upper(),
        log_file=log_file,
        mode=mode,
        webhook_base_url=_env("WEBHOOK_BASE_URL"),
        webhook_path=_env("WEBHOOK_PATH", "/tg"),
        webhook_secret=_env("WEBHOOK_SECRET", "change-me"),
        webhook_host=_env("WEBHOOK_HOST", "0.0.0.0"),
        webhook_port=_env_int("PORT", _env_int("WEBHOOK_PORT", default_port)),
        mini_app_url=mini_app_url,
        telegram_api_base=_env("TELEGRAM_API_BASE", "https://api.telegram.org"),
        crypto_token=_env("CRYPTO_PAY_TOKEN"),
        crypto_api_base=_env("CRYPTO_PAY_API_BASE", "https://pay.crypt.bot/api"),
        crypto_currency_type=_env("CRYPTO_CURRENCY_TYPE", "fiat").lower(),
        crypto_fiat=_env("CRYPTO_FIAT", "RUB").upper(),
        crypto_asset=_env("CRYPTO_ASSET", "USDT").upper(),
        crypto_rub_rate=float(_env("CRYPTO_RUB_RATE", "0") or 0),
        platega_merchant_id=_env("PLATEGA_MERCHANT_ID"),
        platega_secret=_env("PLATEGA_SECRET"),
        platega_api_base=_env("PLATEGA_API_BASE", "https://api.payplatform.cc").rstrip("/"),
        payment_return_url=_env("PAYMENT_RETURN_URL"),
        payment_failed_url=_env("PAYMENT_FAILED_URL"),
        mock_payments=_env_bool("MOCK_PAYMENTS", False),
        payment_poll_interval=_env_int("PAYMENT_POLL_INTERVAL", 6),
        reservation_cleanup_interval=_env_int("RESERVATION_CLEANUP_INTERVAL", 45),
    )

    if not cfg.bot_token:
        raise SystemExit(
            "Не задан BOT_TOKEN. Скопируйте .env.example в .env и заполните значения."
        )
    return cfg
