"""Общая схема и соединения с PostgreSQL или SQLite."""
from __future__ import annotations

import asyncio
import logging
import re
from contextlib import asynccontextmanager
from contextvars import ContextVar
from pathlib import Path
from typing import Any, AsyncIterator, Sequence

import aiosqlite

POSTGRES_SCHEMA_LOCK = 184_770_216

log = logging.getLogger(__name__)

SCHEMA_VERSION = 1

SCHEMA_SQL = """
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

CREATE TABLE IF NOT EXISTS selected_promos (
    user_id INTEGER PRIMARY KEY REFERENCES users (tg_id) ON DELETE CASCADE,
    promo_id INTEGER NOT NULL REFERENCES promos (id) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS restock_subscriptions (
    product_id INTEGER REFERENCES products (id) ON DELETE CASCADE,
    user_id INTEGER REFERENCES users (tg_id) ON DELETE CASCADE,
    next_attempt INTEGER NOT NULL DEFAULT 0,
    PRIMARY KEY (product_id, user_id)
);
CREATE INDEX IF NOT EXISTS idx_restock_due ON restock_subscriptions (next_attempt);
"""


def _dict_factory(cursor: Any, row: Sequence[Any]) -> dict[str, Any]:
    return {column[0]: row[index] for index, column in enumerate(cursor.description)}


# Telegram ID, номера заказов, суммы и Unix-время должны вмещать 64 бита.
POSTGRES_SCHEMA_SQL = re.sub(
    r"\bINTEGER\b",
    "BIGINT",
    SCHEMA_SQL.replace("INTEGER PRIMARY KEY AUTOINCREMENT", "BIGINT GENERATED BY DEFAULT AS IDENTITY PRIMARY KEY"),
)


def _postgres_query(sql: str) -> str:
    """Репозиторий использует ? только для параметров."""
    chunks = sql.split("?")
    return chunks[0] + "".join(f"${index}{chunk}" for index, chunk in enumerate(chunks[1:], 1))


class Database:
    def __init__(self, path: str | Path, *, database_url: str = "") -> None:
        self.path = Path(path)
        self._database_url = database_url
        self._sqlite: aiosqlite.Connection | None = None
        self._pool = None
        self._sqlite_lock = asyncio.Lock()
        self._transaction_connection: ContextVar[tuple[asyncio.Task, Any] | None] = ContextVar(
            "transaction_connection", default=None
        )

    @property
    def is_postgres(self) -> bool:
        return bool(self._database_url)

    async def connect(self) -> None:
        if self.is_postgres:
            await self._connect_postgres()
            return

        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._sqlite = await aiosqlite.connect(str(self.path), isolation_level=None)
        try:
            self._sqlite.row_factory = _dict_factory
            await self._sqlite.execute("PRAGMA journal_mode = WAL")
            await self._sqlite.execute("PRAGMA synchronous = NORMAL")
            await self._sqlite.execute("PRAGMA foreign_keys = ON")
            await self._sqlite.execute("PRAGMA busy_timeout = 5000")
            await self._sqlite.executescript(SCHEMA_SQL)
            await self._sqlite.execute(f"PRAGMA user_version = {SCHEMA_VERSION}")
        except BaseException:
            await self.close()
            raise
        log.info("SQLite подключена: %s", self.path)

    async def _connect_postgres(self) -> None:
        import asyncpg

        try:
            self._pool = await asyncpg.create_pool(
                self._database_url, min_size=1, max_size=5, timeout=10, command_timeout=30
            )
            async with self.transaction():
                await self.execute("SELECT pg_advisory_xact_lock(?)", (POSTGRES_SCHEMA_LOCK,))
                async with self._connection() as conn:
                    await conn.execute(POSTGRES_SCHEMA_SQL)
        except (OSError, ValueError, asyncpg.InterfaceError, asyncpg.PostgresError, asyncio.TimeoutError) as error:
            await self.close()
            raise RuntimeError(
                f"PostgreSQL недоступна или схема не инициализировалась ({type(error).__name__}). "
                "Проверьте DATABASE_URL, доступность базы и права пользователя."
            ) from None
        except BaseException:
            await self.close()
            raise
        log.info("PostgreSQL подключена")

    async def close(self) -> None:
        if self._pool is not None:
            await self._pool.close()
            self._pool = None
        if self._sqlite is not None:
            await self._sqlite.close()
            self._sqlite = None

    def _active_connection(self) -> Any:
        active = self._transaction_connection.get()
        return active[1] if active and active[0] is asyncio.current_task() else None

    @asynccontextmanager
    async def _connection(self) -> AsyncIterator[Any]:
        active = self._active_connection()
        if active is not None:
            yield active
        elif self._pool is not None:
            async with self._pool.acquire() as conn:
                yield conn
        else:
            assert self._sqlite is not None, "База не подключена"
            async with self._sqlite_lock:
                yield self._sqlite

    async def execute(self, sql: str, params: Sequence[Any] = ()) -> int:
        async with self._connection() as conn:
            if self.is_postgres:
                tag = await conn.execute(_postgres_query(sql), *params)
                count = tag.rsplit(" ", 1)[-1]
                return int(count) if count.isdecimal() else 0
            async with conn.execute(sql, params) as cursor:
                return max(0, cursor.rowcount)

    async def executemany(self, sql: str, params: Sequence[Sequence[Any]]) -> None:
        async with self._connection() as conn:
            if self.is_postgres:
                await conn.executemany(_postgres_query(sql), params)
            else:
                async with conn.executemany(sql, params):
                    pass

    async def fetchall(self, sql: str, params: Sequence[Any] = ()) -> list[dict]:
        async with self._connection() as conn:
            if self.is_postgres:
                return [dict(row) for row in await conn.fetch(_postgres_query(sql), *params)]
            async with conn.execute(sql, params) as cursor:
                return list(await cursor.fetchall())

    async def fetchone(self, sql: str, params: Sequence[Any] = ()) -> dict | None:
        async with self._connection() as conn:
            if self.is_postgres:
                row = await conn.fetchrow(_postgres_query(sql), *params)
                return dict(row) if row is not None else None
            async with conn.execute(sql, params) as cursor:
                return await cursor.fetchone()

    async def fetchval(self, sql: str, params: Sequence[Any] = (), default: Any = None) -> Any:
        row = await self.fetchone(sql, params)
        return next(iter(row.values())) if row else default

    @asynccontextmanager
    async def transaction(self) -> AsyncIterator[None]:
        if self._active_connection() is not None:
            yield
            return
        async with self._connection() as conn:
            token = self._transaction_connection.set((asyncio.current_task(), conn))
            try:
                if self.is_postgres:
                    async with conn.transaction():
                        yield
                else:
                    await conn.execute("BEGIN IMMEDIATE")
                    try:
                        yield
                        await conn.commit()
                    except BaseException:
                        await conn.rollback()
                        raise
            finally:
                self._transaction_connection.reset(token)
