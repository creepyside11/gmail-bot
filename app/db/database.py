"""Подключение к SQLite (aiosqlite) и схема базы."""
from __future__ import annotations

import asyncio
import logging
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any, AsyncIterator, Sequence

import aiosqlite

log = logging.getLogger(__name__)

SCHEMA_VERSION = 1

SCHEMA_SQL = """
PRAGMA journal_mode = WAL;
PRAGMA synchronous = NORMAL;
PRAGMA foreign_keys = ON;

CREATE TABLE IF NOT EXISTS users (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    tg_id           INTEGER NOT NULL UNIQUE,
    username        TEXT,
    first_name      TEXT,
    balance_kop     INTEGER NOT NULL DEFAULT 0,
    total_spent_kop INTEGER NOT NULL DEFAULT 0,
    orders_count    INTEGER NOT NULL DEFAULT 0,
    is_admin        INTEGER NOT NULL DEFAULT 0,
    is_banned       INTEGER NOT NULL DEFAULT 0,
    referrer_id     INTEGER,
    ref_earned_kop  INTEGER NOT NULL DEFAULT 0,
    note            TEXT,
    created_at      INTEGER NOT NULL,
    last_seen_at    INTEGER NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_users_username ON users (username);

CREATE TABLE IF NOT EXISTS products (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    code        TEXT UNIQUE,
    title       TEXT NOT NULL,
    emoji       TEXT NOT NULL DEFAULT '📧',
    description TEXT NOT NULL DEFAULT '',
    price_kop   INTEGER NOT NULL DEFAULT 0,
    warranty    TEXT NOT NULL DEFAULT '',
    is_active   INTEGER NOT NULL DEFAULT 1,
    sort        INTEGER NOT NULL DEFAULT 100,
    created_at  INTEGER NOT NULL
);

CREATE TABLE IF NOT EXISTS stock_items (
    id             INTEGER PRIMARY KEY AUTOINCREMENT,
    product_id     INTEGER NOT NULL REFERENCES products (id) ON DELETE CASCADE,
    credentials    TEXT NOT NULL,
    status         TEXT NOT NULL DEFAULT 'available',
    order_id       INTEGER,
    reserved_until INTEGER,
    note           TEXT,
    created_at     INTEGER NOT NULL,
    sold_at        INTEGER
);
CREATE INDEX IF NOT EXISTS idx_stock_product_status ON stock_items (product_id, status);
CREATE UNIQUE INDEX IF NOT EXISTS idx_stock_unique ON stock_items (product_id, credentials);

CREATE TABLE IF NOT EXISTS orders (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id         INTEGER NOT NULL,
    product_id      INTEGER,
    kind            TEXT NOT NULL DEFAULT 'purchase',
    qty             INTEGER NOT NULL DEFAULT 1,
    unit_price_kop  INTEGER NOT NULL DEFAULT 0,
    subtotal_kop    INTEGER NOT NULL DEFAULT 0,
    discount_kop    INTEGER NOT NULL DEFAULT 0,
    total_kop       INTEGER NOT NULL DEFAULT 0,
    promo_id        INTEGER,
    promo_code      TEXT,
    method          TEXT NOT NULL DEFAULT '',
    provider        TEXT NOT NULL DEFAULT '',
    external_id     TEXT,
    pay_url         TEXT,
    status          TEXT NOT NULL DEFAULT 'pending',
    credentials     TEXT,
    note            TEXT,
    created_at      INTEGER NOT NULL,
    expires_at      INTEGER,
    paid_at         INTEGER,
    delivered_at    INTEGER,
    updated_at      INTEGER
);
CREATE INDEX IF NOT EXISTS idx_orders_user ON orders (user_id);
CREATE INDEX IF NOT EXISTS idx_orders_status ON orders (status);
CREATE INDEX IF NOT EXISTS idx_orders_external ON orders (external_id);

CREATE TABLE IF NOT EXISTS promos (
    id             INTEGER PRIMARY KEY AUTOINCREMENT,
    code           TEXT NOT NULL UNIQUE,
    kind           TEXT NOT NULL DEFAULT 'percent',
    value          INTEGER NOT NULL,
    min_total_kop  INTEGER NOT NULL DEFAULT 0,
    max_uses       INTEGER NOT NULL DEFAULT 0,
    uses           INTEGER NOT NULL DEFAULT 0,
    per_user_limit INTEGER NOT NULL DEFAULT 1,
    expires_at     INTEGER,
    is_active      INTEGER NOT NULL DEFAULT 1,
    created_at     INTEGER NOT NULL
);

CREATE TABLE IF NOT EXISTS promo_uses (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    promo_id   INTEGER NOT NULL,
    user_id    INTEGER NOT NULL,
    order_id   INTEGER,
    created_at INTEGER NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_promo_uses ON promo_uses (promo_id, user_id);

CREATE TABLE IF NOT EXISTS settings (
    key   TEXT PRIMARY KEY,
    value TEXT NOT NULL DEFAULT ''
);

CREATE TABLE IF NOT EXISTS admin_logs (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    admin_id   INTEGER,
    action     TEXT NOT NULL,
    details    TEXT,
    created_at INTEGER NOT NULL
);

CREATE TABLE IF NOT EXISTS broadcasts (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    text       TEXT NOT NULL,
    photo      TEXT,
    sent       INTEGER NOT NULL DEFAULT 0,
    failed     INTEGER NOT NULL DEFAULT 0,
    status     TEXT NOT NULL DEFAULT 'draft',
    created_at INTEGER NOT NULL
);

CREATE TABLE IF NOT EXISTS payments (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    order_id    INTEGER NOT NULL,
    provider    TEXT NOT NULL,
    external_id TEXT,
    amount_kop  INTEGER NOT NULL DEFAULT 0,
    status      TEXT NOT NULL DEFAULT 'pending',
    raw         TEXT,
    created_at  INTEGER NOT NULL,
    updated_at  INTEGER NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_payments_order ON payments (order_id);
"""


def _dict_factory(cursor: Any, row: Sequence[Any]) -> dict[str, Any]:
    return {column[0]: row[index] for index, column in enumerate(cursor.description)}


class Database:
    def __init__(self, path: str | Path) -> None:
        self.path = Path(path)
        self.conn: aiosqlite.Connection | None = None
        self._in_transaction = False
        self._lock = asyncio.Lock()

    async def connect(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.conn = await aiosqlite.connect(str(self.path), isolation_level=None)
        self.conn.row_factory = _dict_factory
        await self.conn.execute("PRAGMA journal_mode = WAL")
        await self.conn.execute("PRAGMA synchronous = NORMAL")
        await self.conn.execute("PRAGMA foreign_keys = ON")
        await self.conn.execute("PRAGMA busy_timeout = 5000")
        await self.conn.executescript(SCHEMA_SQL)
        await self.conn.execute(f"PRAGMA user_version = {SCHEMA_VERSION}")
        await self.conn.commit()
        log.info("База данных подключена: %s", self.path)

    async def close(self) -> None:
        if self.conn is not None:
            await self.conn.close()
            self.conn = None

    # --------------------------------------------------------------- запросы
    async def execute(self, sql: str, params: Sequence[Any] = ()) -> Any:
        assert self.conn is not None, "База не подключена"
        return await self.conn.execute(sql, params)

    async def executemany(self, sql: str, params: Sequence[Sequence[Any]]) -> Any:
        assert self.conn is not None, "База не подключена"
        return await self.conn.executemany(sql, params)

    async def fetchall(self, sql: str, params: Sequence[Any] = ()) -> list[dict]:
        assert self.conn is not None, "База не подключена"
        async with self.conn.execute(sql, params) as cursor:
            return list(await cursor.fetchall())

    async def fetchone(self, sql: str, params: Sequence[Any] = ()) -> dict | None:
        assert self.conn is not None, "База не подключена"
        async with self.conn.execute(sql, params) as cursor:
            return await cursor.fetchone()

    async def fetchval(self, sql: str, params: Sequence[Any] = (), default: Any = None) -> Any:
        row = await self.fetchone(sql, params)
        if not row:
            return default
        return next(iter(row.values()))

    @asynccontextmanager
    async def transaction(self) -> AsyncIterator[None]:
        """Транзакция с защитой от вложенности."""
        assert self.conn is not None, "База не подключена"
        if self._in_transaction:
            yield
            return
        self._in_transaction = True
        await self.conn.execute("BEGIN IMMEDIATE")
        try:
            yield
        except BaseException:
            await self.conn.rollback()
            raise
        else:
            await self.conn.commit()
        finally:
            self._in_transaction = False
