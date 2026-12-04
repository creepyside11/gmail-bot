"""Все запросы к базе данных."""
from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone
from typing import Any, Iterable, Sequence

from app.db.database import Database
from app.utils import now_ts

ORDER_STATUSES = ("pending", "paid", "delivered", "canceled", "expired", "refunded", "failed")
PAID_STATUSES = ("paid", "delivered")

DEFAULT_SETTINGS: dict[str, str] = {
    "shop_name": "Baltika Market",
    "welcome_text": "",
    "support_username": "",
    "faq_text": "",
    "referral_percent": "10",
    "min_topup_kop": "10000",
    "order_ttl_minutes": "20",
    "payments_crypto": "1",
    "payments_sbp": "1",
    "payments_card": "1",
    "payments_balance": "1",
    "mock_payments": "0",
    "usdt_rub_rate": "95",
    "notify_admins": "1",
    "low_stock_threshold": "5",
    "auto_delivery": "1",
    "topup_enabled": "1",
    "promo_enabled": "1",
    "maintenance": "0",
}

DEFAULT_PRODUCTS = [
    {
        "code": "gmail-fresh",
        "title": "Gmail — свежие аккаунты",
        "emoji": "📧",
        "description": "Новые Gmail-аккаунты с отлежкой 1–3 дня.\nПодходят для регистраций, рассылок и работы с сервисами Google.",
        "price_kop": 4900,
        "warranty": "24 часа",
        "sort": 10,
    },
    {
        "code": "gmail-aged",
        "title": "Gmail — отлежка 30+ дней",
        "emoji": "🗓",
        "description": "Аккаунты с отлежкой от 30 дней и заполненным профилем.\nПовышенное доверие, реже требуют SMS-подтверждения.",
        "price_kop": 9900,
        "warranty": "48 часов",
        "sort": 20,
    },
    {
        "code": "gmail-usa",
        "title": "Gmail — США (US IP)",
        "emoji": "🇺🇸",
        "description": "Аккаунты, зарегистрированные с американских IP.\nПодходят для работы с US-сервисами.",
        "price_kop": 14900,
        "warranty": "48 часов",
        "sort": 30,
    },
]


class Repo:
    def __init__(self, db: Database) -> None:
        self.db = db

    # ==================================================================
    #  Пользователи
    # ==================================================================
    async def ensure_user(self, tg_id: int, username: str | None, first_name: str | None) -> dict:
        now = now_ts()
        row = await self.db.fetchone(
            "INSERT INTO users (tg_id, username, first_name, created_at, last_seen_at)"
            " VALUES (?, ?, ?, ?, ?) ON CONFLICT(tg_id) DO UPDATE SET"
            " username = excluded.username, first_name = excluded.first_name,"
            " last_seen_at = excluded.last_seen_at RETURNING *",
            (tg_id, username, first_name, now, now),
        )
        return row or {}

    async def get_user(self, tg_id: int) -> dict | None:
        return await self.db.fetchone("SELECT * FROM users WHERE tg_id = ?", (tg_id,))

    async def set_ban(self, tg_id: int, banned: bool) -> None:
        await self.db.execute("UPDATE users SET is_banned = ? WHERE tg_id = ?", (int(banned), tg_id))

    async def set_admin(self, tg_id: int, is_admin: bool) -> None:
        await self.db.execute("UPDATE users SET is_admin = ? WHERE tg_id = ?", (int(is_admin), tg_id))

    async def list_admins(self) -> list[dict]:
        return await self.db.fetchall(
            "SELECT tg_id, username, first_name FROM users WHERE is_admin = 1 ORDER BY id"
        )

    async def adjust_balance(self, tg_id: int, delta_kop: int) -> int:
        return int(await self.db.fetchval(
            "UPDATE users SET balance_kop = balance_kop + ? WHERE tg_id = ? RETURNING balance_kop",
            (delta_kop, tg_id), 0,
        ))

    async def debit_balance(self, tg_id: int, amount_kop: int) -> bool:
        return bool(await self.db.execute(
            "UPDATE users SET balance_kop = balance_kop - ? WHERE tg_id = ? AND balance_kop >= ?",
            (amount_kop, tg_id, amount_kop),
        ))

    async def add_spent(self, tg_id: int, kop: int) -> None:
        await self.db.execute(
            "UPDATE users SET total_spent_kop = total_spent_kop + ?, orders_count = orders_count + 1"
            " WHERE tg_id = ?",
            (kop, tg_id),
        )

    async def add_ref_earned(self, tg_id: int, kop: int) -> None:
        await self.db.execute(
            "UPDATE users SET ref_earned_kop = ref_earned_kop + ? WHERE tg_id = ?", (kop, tg_id)
        )

    async def set_referrer(self, tg_id: int, referrer_id: int) -> bool:
        row = await self.db.fetchone("SELECT referrer_id FROM users WHERE tg_id = ?", (tg_id,))
        if not row or row.get("referrer_id"):
            return False
        if referrer_id == tg_id:
            return False
        await self.db.execute("UPDATE users SET referrer_id = ? WHERE tg_id = ?", (referrer_id, tg_id))
        return True

    async def count_users(self, today: bool = False) -> int:
        if today:
            start = int(
                datetime.now(timezone.utc).replace(hour=0, minute=0, second=0, microsecond=0).timestamp()
            )
            return int(await self.db.fetchval("SELECT COUNT(*) FROM users WHERE created_at >= ?", (start,), 0))
        return int(await self.db.fetchval("SELECT COUNT(*) FROM users", (), 0))

    async def list_users(self, offset: int = 0, limit: int = 20) -> list[dict]:
        return await self.db.fetchall(
            "SELECT * FROM users ORDER BY id DESC LIMIT ? OFFSET ?", (limit, offset)
        )

    async def search_users(self, query: str, limit: int = 10) -> list[dict]:
        query = (query or "").strip().lstrip("@")
        if not query:
            return []
        pattern = f"%{query}%"
        return await self.db.fetchall(
            "SELECT * FROM users WHERE CAST(tg_id AS TEXT) LIKE ? OR LOWER(username) LIKE LOWER(?)"
            " ORDER BY id DESC LIMIT ?",
            (pattern, pattern, limit),
        )

    async def all_user_ids(self) -> list[int]:
        rows = await self.db.fetchall("SELECT tg_id FROM users WHERE is_banned = 0 ORDER BY id")
        return [int(row["tg_id"]) for row in rows]

    async def count_referrals(self, tg_id: int) -> int:
        return int(
            await self.db.fetchval("SELECT COUNT(*) FROM users WHERE referrer_id = ?", (tg_id,), 0)
        )

    async def user_stats(self, tg_id: int) -> dict:
        row = await self.db.fetchone(
            "SELECT COUNT(*) AS orders,"
            " COALESCE(SUM(CASE WHEN status IN ('paid','delivered') THEN total_kop ELSE 0 END), 0) AS spent"
            " FROM orders WHERE user_id = ? AND kind = 'purchase'",
            (tg_id,),
        )
        return row or {"orders": 0, "spent": 0}

    # ==================================================================
    #  Товары
    # ==================================================================
    async def list_products(self, active_only: bool = False) -> list[dict]:
        sql = (
            "SELECT p.*,"
            " (SELECT COUNT(*) FROM stock_items s WHERE s.product_id = p.id AND s.status = 'available')"
            "   AS stock_available,"
            " (SELECT COUNT(*) FROM stock_items s WHERE s.product_id = p.id AND s.status = 'sold')"
            "   AS stock_sold"
            " FROM products p"
        )
        if active_only:
            sql += " WHERE p.is_active = 1"
        sql += " ORDER BY p.sort, p.id"
        return await self.db.fetchall(sql)

    async def get_product(self, product_id: int) -> dict | None:
        return await self.db.fetchone(
            "SELECT p.*,"
            " (SELECT COUNT(*) FROM stock_items s WHERE s.product_id = p.id AND s.status = 'available')"
            "   AS stock_available"
            " FROM products p WHERE p.id = ?",
            (product_id,),
        )

    async def get_product_by_code(self, code: str) -> dict | None:
        return await self.db.fetchone("SELECT * FROM products WHERE code = ?", (code,))

    async def create_product(
        self,
        title: str,
        price_kop: int,
        description: str = "",
        emoji: str = "📧",
        warranty: str = "",
        code: str | None = None,
    ) -> int:
        product_id = await self.db.fetchval(
            "INSERT INTO products (code, title, emoji, description, price_kop, warranty, sort, created_at)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?) RETURNING id",
            (
                code,
                title,
                emoji or "📧",
                description,
                price_kop,
                warranty,
                int(await self.db.fetchval("SELECT COALESCE(MAX(sort), 0) + 10 FROM products", (), 10)),
                now_ts(),
            ),
        )
        return int(product_id)

    async def update_product(self, product_id: int, **fields: Any) -> None:
        allowed = {"title", "description", "price_kop", "emoji", "warranty", "is_active", "sort", "code"}
        updates = {key: value for key, value in fields.items() if key in allowed}
        if not updates:
            return
        assignments = ", ".join(f"{key} = ?" for key in updates)
        await self.db.execute(
            f"UPDATE products SET {assignments} WHERE id = ?", (*updates.values(), product_id)
        )

    async def delete_product(self, product_id: int) -> None:
        await self.db.execute("DELETE FROM products WHERE id = ?", (product_id,))

    # ==================================================================
    #  Склад
    # ==================================================================
    async def add_stock(self, product_id: int, items: Iterable[str]) -> tuple[int, list[str]]:
        now = now_ts()
        added = 0
        duplicates: list[str] = []
        for item in items:
            item = item.strip()
            if not item:
                continue
            inserted = await self.db.execute(
                "INSERT INTO stock_items (product_id, credentials, status, created_at)"
                " VALUES (?, ?, 'available', ?) ON CONFLICT(product_id, credentials) DO NOTHING",
                (product_id, item, now),
            )
            if inserted:
                added += 1
            else:
                duplicates.append(item)
        return added, duplicates

    async def available_count(self, product_id: int) -> int:
        return int(
            await self.db.fetchval(
                "SELECT COUNT(*) FROM stock_items WHERE product_id = ? AND status = 'available'",
                (product_id,),
                0,
            )
        )

    async def total_available(self) -> int:
        return int(
            await self.db.fetchval(
                "SELECT COUNT(*) FROM stock_items WHERE status = 'available'", (), 0
            )
        )

    async def reserve_stock(
        self, product_id: int, qty: int, order_id: int, ttl_seconds: int
    ) -> list[int]:
        """Атомарно бронирует qty позиций. Пустой список — не хватило товара."""
        if qty <= 0:
            return []
        now = now_ts()
        lock_rows = " FOR UPDATE" if self.db.is_postgres else ""
        async with self.db.transaction():
            rows = await self.db.fetchall(
                "SELECT id FROM stock_items WHERE product_id = ? AND status = 'available'"
                " ORDER BY id LIMIT ?" + lock_rows,
                (product_id, qty),
            )
            if len(rows) < qty:
                return []
            ids = [int(row["id"]) for row in rows]
            placeholders = ",".join("?" for _ in ids)
            await self.db.execute(
                f"UPDATE stock_items SET status = 'reserved', order_id = ?, reserved_until = ?"
                f" WHERE id IN ({placeholders})",
                (order_id, now + ttl_seconds, *ids),
            )
        return ids

    async def release_order_stock(self, order_id: int) -> int:
        affected = await self.db.execute(
            "UPDATE stock_items SET status = 'available', order_id = NULL, reserved_until = NULL"
            " WHERE order_id = ? AND status = 'reserved'",
            (order_id,),
        )
        return affected

    async def mark_order_stock_sold(self, order_id: int) -> int:
        affected = await self.db.execute(
            "UPDATE stock_items SET status = 'sold', sold_at = ?, reserved_until = NULL"
            " WHERE order_id = ? AND status IN ('reserved', 'available')",
            (now_ts(), order_id),
        )
        return affected

    async def order_stock_items(self, order_id: int) -> list[dict]:
        return await self.db.fetchall(
            "SELECT * FROM stock_items WHERE order_id = ? AND status = 'sold' ORDER BY id",
            (order_id,),
        )

    async def stock_breakdown(self, product_id: int | None = None) -> dict[str, int]:
        sql = "SELECT status, COUNT(*) AS cnt FROM stock_items"
        params: Sequence[Any] = ()
        if product_id:
            sql += " WHERE product_id = ?"
            params = (product_id,)
        sql += " GROUP BY status"
        rows = await self.db.fetchall(sql, params)
        return {row["status"]: int(row["cnt"]) for row in rows}

    async def list_stock(
        self, product_id: int | None = None, status: str | None = None, limit: int = 10, offset: int = 0
    ) -> list[dict]:
        clauses: list[str] = []
        params: list[Any] = []
        if product_id:
            clauses.append("product_id = ?")
            params.append(product_id)
        if status:
            clauses.append("status = ?")
            params.append(status)
        where = f" WHERE {' AND '.join(clauses)}" if clauses else ""
        params.extend([limit, offset])
        return await self.db.fetchall(
            f"SELECT * FROM stock_items{where} ORDER BY id DESC LIMIT ? OFFSET ?", tuple(params)
        )

    async def count_stock(self, product_id: int | None = None, status: str | None = None) -> int:
        clauses: list[str] = []
        params: list[Any] = []
        if product_id:
            clauses.append("product_id = ?")
            params.append(product_id)
        if status:
            clauses.append("status = ?")
            params.append(status)
        where = f" WHERE {' AND '.join(clauses)}" if clauses else ""
        return int(await self.db.fetchval(f"SELECT COUNT(*) FROM stock_items{where}", tuple(params), 0))

    async def delete_stock_item(self, item_id: int) -> bool:
        affected = await self.db.execute(
            "DELETE FROM stock_items WHERE id = ? AND status != 'sold'", (item_id,)
        )
        return bool(affected)

    async def clear_available_stock(self, product_id: int) -> int:
        affected = await self.db.execute(
            "DELETE FROM stock_items WHERE product_id = ? AND status = 'available'", (product_id,)
        )
        return affected

    async def expire_reservations(self) -> int:
        affected = await self.db.execute(
            "UPDATE stock_items SET status = 'available', order_id = NULL, reserved_until = NULL"
            " WHERE status = 'reserved' AND reserved_until IS NOT NULL AND reserved_until < ?",
            (now_ts(),),
        )
        return affected

    async def export_stock(self, product_id: int | None = None, status: str | None = None) -> list[dict]:
        return await self.list_stock(product_id, status, limit=100000, offset=0)

    async def low_stock_products(self, threshold: int) -> list[dict]:
        return await self.db.fetchall(
            "SELECT * FROM ("
            "  SELECT p.id, p.title,"
            "   (SELECT COUNT(*) FROM stock_items s"
            "     WHERE s.product_id = p.id AND s.status = 'available') AS stock_available"
            "  FROM products p WHERE p.is_active = 1"
            ") AS available WHERE stock_available <= ? ORDER BY stock_available",
            (threshold,),
        )

    # ==================================================================
    #  Заказы
    # ==================================================================
    async def create_order(
        self,
        user_id: int,
        *,
        product_id: int | None = None,
        kind: str = "purchase",
        qty: int = 1,
        unit_price_kop: int = 0,
        subtotal_kop: int = 0,
        discount_kop: int = 0,
        total_kop: int = 0,
        promo_id: int | None = None,
        promo_code: str | None = None,
        method: str = "",
        expires_at: int | None = None,
    ) -> dict:
        now = now_ts()
        order_id = await self.db.fetchval(
            "INSERT INTO orders (user_id, product_id, kind, qty, unit_price_kop, subtotal_kop,"
            " discount_kop, total_kop, promo_id, promo_code, method, status, created_at,"
            " expires_at, updated_at)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'pending', ?, ?, ?) RETURNING id",
            (
                user_id,
                product_id,
                kind,
                qty,
                unit_price_kop,
                subtotal_kop,
                discount_kop,
                total_kop,
                promo_id,
                promo_code,
                method,
                now,
                expires_at,
                now,
            ),
        )
        order = await self.get_order(int(order_id))
        return order or {}

    async def get_order(self, order_id: int) -> dict | None:
        return await self.db.fetchone(
            "SELECT o.*, p.title AS product_title, p.emoji AS product_emoji"
            " FROM orders o LEFT JOIN products p ON p.id = o.product_id WHERE o.id = ?",
            (order_id,),
        )

    async def list_user_orders(self, user_id: int, limit: int = 5, offset: int = 0) -> list[dict]:
        return await self.db.fetchall(
            "SELECT o.*, p.title AS product_title, p.emoji AS product_emoji"
            " FROM orders o LEFT JOIN products p ON p.id = o.product_id"
            " WHERE o.user_id = ? AND o.kind = 'purchase' ORDER BY o.id DESC LIMIT ? OFFSET ?",
            (user_id, limit, offset),
        )

    async def count_user_orders(self, user_id: int) -> int:
        return int(
            await self.db.fetchval(
                "SELECT COUNT(*) FROM orders WHERE user_id = ? AND kind = 'purchase'", (user_id,), 0
            )
        )

    async def list_orders(
        self,
        status: str | None = None,
        limit: int = 10,
        offset: int = 0,
        search: str | None = None,
    ) -> list[dict]:
        clauses: list[str] = []
        params: list[Any] = []
        if status:
            if status == "paid":
                clauses.append("o.status IN ('paid', 'delivered')")
            else:
                clauses.append("o.status = ?")
                params.append(status)
        if search:
            pattern = f"%{search.strip()}%"
            clauses.append("(CAST(o.id AS TEXT) LIKE ? OR CAST(o.user_id AS TEXT) LIKE ?)")
            params.extend([pattern, pattern])
        where = f" WHERE {' AND '.join(clauses)}" if clauses else ""
        params.extend([limit, offset])
        return await self.db.fetchall(
            "SELECT o.*, p.title AS product_title, p.emoji AS product_emoji,"
            " u.username AS user_username"
            " FROM orders o"
            " LEFT JOIN products p ON p.id = o.product_id"
            " LEFT JOIN users u ON u.tg_id = o.user_id"
            f"{where} ORDER BY o.id DESC LIMIT ? OFFSET ?",
            tuple(params),
        )

    async def count_orders(self, status: str | None = None) -> int:
        if not status:
            return int(await self.db.fetchval("SELECT COUNT(*) FROM orders", (), 0))
        if status == "paid":
            return int(
                await self.db.fetchval("SELECT COUNT(*) FROM orders WHERE status IN ('paid','delivered')", (), 0)
            )
        return int(await self.db.fetchval("SELECT COUNT(*) FROM orders WHERE status = ?", (status,), 0))

    async def set_order_payment(
        self, order_id: int, *, method: str, provider: str, external_id: str | None, pay_url: str | None
    ) -> None:
        await self.db.execute(
            "UPDATE orders SET method = ?, provider = ?, external_id = ?, pay_url = ?, updated_at = ?"
            " WHERE id = ?",
            (method, provider, external_id, pay_url, now_ts(), order_id),
        )

    async def mark_paid(self, order_id: int) -> bool:
        affected = await self.db.execute(
            "UPDATE orders SET status = 'paid', paid_at = ?, updated_at = ?"
            " WHERE id = ? AND status IN ('pending', 'canceled', 'expired')",
            (now_ts(), now_ts(), order_id),
        )
        return bool(affected)

    async def mark_delivered(self, order_id: int, credentials: str) -> None:
        await self.db.execute(
            "UPDATE orders SET status = 'delivered', credentials = ?, delivered_at = ?, updated_at = ?"
            " WHERE id = ?",
            (credentials, now_ts(), now_ts(), order_id),
        )

    async def set_order_status(self, order_id: int, status: str, note: str | None = None) -> None:
        if note is None:
            await self.db.execute(
                "UPDATE orders SET status = ?, updated_at = ? WHERE id = ?",
                (status, now_ts(), order_id),
            )
        else:
            await self.db.execute(
                "UPDATE orders SET status = ?, note = ?, updated_at = ? WHERE id = ?",
                (status, note, now_ts(), order_id),
            )

    async def pending_orders(self, limit: int = 50) -> list[dict]:
        return await self.db.fetchall(
            "SELECT o.*, p.title AS product_title FROM orders o"
            " LEFT JOIN products p ON p.id = o.product_id"
            " WHERE o.status = 'pending' AND o.external_id IS NOT NULL"
            " ORDER BY o.id LIMIT ?",
            (limit,),
        )

    async def expire_pending_orders(self) -> list[dict]:
        now = now_ts()
        rows = await self.db.fetchall(
            "SELECT * FROM orders WHERE status = 'pending' AND expires_at IS NOT NULL AND expires_at < ?",
            (now,),
        )
        expired: list[dict] = []
        for row in rows:
            async with self.db.transaction():
                affected = await self.db.execute(
                    "UPDATE orders SET status = 'expired', updated_at = ? WHERE id = ? AND status = 'pending'",
                    (now, row["id"]),
                )
                if affected:
                    await self.release_order_stock(int(row["id"]))
                    expired.append(row)
        return expired

    async def orders_stats(self) -> dict:
        start_today = int(
            datetime.now(timezone.utc).replace(hour=0, minute=0, second=0, microsecond=0).timestamp()
        )
        week_ago = now_ts() - 7 * 86400
        row = await self.db.fetchone(
            "SELECT"
            " COUNT(*) AS total,"
            " COALESCE(SUM(CASE WHEN status IN ('paid','delivered') THEN 1 ELSE 0 END), 0) AS paid,"
            " COALESCE(SUM(CASE WHEN status = 'pending' THEN 1 ELSE 0 END), 0) AS pending,"
            " COALESCE(SUM(CASE WHEN status = 'canceled' THEN 1 ELSE 0 END), 0) AS canceled,"
            " COALESCE(SUM(CASE WHEN status IN ('paid','delivered') AND kind = 'purchase'"
            "   THEN total_kop ELSE 0 END), 0) AS revenue,"
            " COALESCE(SUM(CASE WHEN status IN ('paid','delivered') AND kind = 'purchase'"
            "   AND paid_at >= ? THEN total_kop ELSE 0 END), 0) AS revenue_today,"
            " COALESCE(SUM(CASE WHEN status IN ('paid','delivered') AND kind = 'purchase'"
            "   AND paid_at >= ? THEN total_kop ELSE 0 END), 0) AS revenue_week,"
            " COALESCE(SUM(CASE WHEN status IN ('paid','delivered') AND kind = 'topup'"
            "   THEN total_kop ELSE 0 END), 0) AS topup_total"
            " FROM orders",
            (start_today, week_ago),
        )
        stats = row or {}
        paid = int(stats.get("paid") or 0)
        revenue = int(stats.get("revenue") or 0)
        stats["avg_check"] = int(revenue / paid) if paid else 0
        return stats

    async def revenue_by_day(self, days: int = 7) -> list[dict]:
        since = int(
            (datetime.now(timezone.utc) - timedelta(days=days - 1))
            .replace(hour=0, minute=0, second=0, microsecond=0)
            .timestamp()
        )
        day = (
            "TO_CHAR(TO_TIMESTAMP(paid_at), 'DD.MM')" if self.db.is_postgres
            else "strftime('%d.%m', paid_at, 'unixepoch', 'localtime')"
        )
        rows = await self.db.fetchall(
            f"SELECT {day} AS day,"
            " COUNT(*) AS orders, COALESCE(SUM(total_kop), 0) AS revenue"
            " FROM orders WHERE status IN ('paid','delivered') AND paid_at >= ?"
            " GROUP BY day ORDER BY MIN(paid_at)",
            (since,),
        )
        return rows

    async def top_products(self, limit: int = 5) -> list[dict]:
        return await self.db.fetchall(
            "SELECT p.title, COUNT(o.id) AS orders, COALESCE(SUM(o.total_kop), 0) AS revenue"
            " FROM orders o JOIN products p ON p.id = o.product_id"
            " WHERE o.status IN ('paid','delivered')"
            " GROUP BY p.id ORDER BY revenue DESC LIMIT ?",
            (limit,),
        )

    async def export_orders(self, status: str | None = None, limit: int = 5000) -> list[dict]:
        return await self.list_orders(status=status, limit=limit, offset=0)

    async def last_order(self, user_id: int) -> dict | None:
        return await self.db.fetchone(
            "SELECT * FROM orders WHERE user_id = ? AND kind = 'purchase' ORDER BY id DESC LIMIT 1",
            (user_id,),
        )

    async def user_pending_orders(self, user_id: int) -> list[dict]:
        return await self.db.fetchall(
            "SELECT * FROM orders WHERE user_id = ? AND status = 'pending' ORDER BY id",
            (user_id,),
        )

    async def get_order_by_external(self, external_id: str) -> dict | None:
        return await self.db.fetchone(
            "SELECT o.*, p.title AS product_title, p.emoji AS product_emoji"
            " FROM orders o LEFT JOIN products p ON p.id = o.product_id"
            " WHERE o.external_id = ? ORDER BY o.id DESC LIMIT 1",
            (str(external_id),),
        )

    async def orders_to_check(self, limit: int = 100, window_hours: int = 24) -> list[dict]:
        """Заказы, по которым ещё имеет смысл опрашивать провайдера."""
        since = now_ts() - window_hours * 3600
        return await self.db.fetchall(
            "SELECT o.*, p.title AS product_title FROM orders o"
            " LEFT JOIN products p ON p.id = o.product_id"
            " WHERE o.status IN ('pending', 'expired', 'canceled')"
            "   AND o.external_id IS NOT NULL AND o.created_at >= ?"
            " ORDER BY o.id DESC LIMIT ?",
            (since, limit),
        )

    # ==================================================================
    #  Промокоды
    # ==================================================================
    async def create_promo(
        self,
        code: str,
        kind: str,
        value: int,
        min_total_kop: int = 0,
        max_uses: int = 0,
        per_user_limit: int = 1,
        expires_at: int | None = None,
    ) -> int:
        promo_id = await self.db.fetchval(
            "INSERT INTO promos (code, kind, value, min_total_kop, max_uses, per_user_limit,"
            " expires_at, is_active, created_at) VALUES (?, ?, ?, ?, ?, ?, ?, 1, ?) RETURNING id",
            (code.upper(), kind, value, min_total_kop, max_uses, per_user_limit, expires_at, now_ts()),
        )
        return int(promo_id)

    async def list_promos(self, active_only: bool = False) -> list[dict]:
        sql = "SELECT * FROM promos"
        if active_only:
            sql += " WHERE is_active = 1"
        sql += " ORDER BY id DESC"
        return await self.db.fetchall(sql)

    async def get_promo(self, code: str) -> dict | None:
        return await self.db.fetchone("SELECT * FROM promos WHERE code = ?", (code.strip().upper(),))

    async def get_promo_by_id(self, promo_id: int) -> dict | None:
        return await self.db.fetchone("SELECT * FROM promos WHERE id = ?", (promo_id,))

    async def delete_promo(self, promo_id: int) -> None:
        await self.db.execute("DELETE FROM promos WHERE id = ?", (promo_id,))

    async def toggle_promo(self, promo_id: int, active: bool) -> None:
        await self.db.execute("UPDATE promos SET is_active = ? WHERE id = ?", (int(active), promo_id))

    async def validate_promo(self, code: str, user_id: int, subtotal_kop: int | None = None) -> tuple[dict | None, str | None]:
        promo = await self.get_promo(code)
        if not promo:
            return None, "Промокод не найден"
        if not promo["is_active"]:
            return None, "Промокод отключён"
        if promo["expires_at"] and int(promo["expires_at"]) < now_ts():
            return None, "Срок действия промокода истёк"
        if promo["max_uses"] and int(promo["uses"]) >= int(promo["max_uses"]):
            return None, "Лимит использований промокода исчерпан"
        if subtotal_kop is not None and subtotal_kop < int(promo["min_total_kop"] or 0):
            return None, "Сумма заказа слишком мала для этого промокода"
        used = int(
            await self.db.fetchval(
                "SELECT COUNT(*) FROM promo_uses WHERE promo_id = ? AND user_id = ?",
                (promo["id"], user_id),
                0,
            )
        )
        if promo["per_user_limit"] and used >= int(promo["per_user_limit"]):
            return None, "Вы уже использовали этот промокод"
        return promo, None

    @staticmethod
    def promo_discount(promo: dict, subtotal_kop: int) -> int:
        if promo["kind"] == "percent":
            return min(subtotal_kop, subtotal_kop * int(promo["value"]) // 100)
        return min(subtotal_kop, int(promo["value"]))

    async def use_promo(self, promo_id: int, user_id: int, order_id: int) -> None:
        async with self.db.transaction():
            await self.db.execute(
                "INSERT INTO promo_uses (promo_id, user_id, order_id, created_at) VALUES (?, ?, ?, ?)",
                (promo_id, user_id, order_id, now_ts()),
            )
            await self.db.execute("UPDATE promos SET uses = uses + 1 WHERE id = ?", (promo_id,))
            await self.db.execute(
                "DELETE FROM selected_promos WHERE user_id = ? AND promo_id = ?", (user_id, promo_id)
            )

    async def selected_promo(self, user_id: int) -> str | None:
        return await self.db.fetchval(
            "SELECT p.code FROM selected_promos s JOIN promos p ON p.id = s.promo_id"
            " WHERE s.user_id = ? AND p.is_active = 1 AND (p.expires_at IS NULL OR p.expires_at >= ?)",
            (user_id, now_ts()),
        )

    async def select_promo(self, user_id: int, promo_id: int | None) -> None:
        if promo_id is None:
            await self.db.execute("DELETE FROM selected_promos WHERE user_id = ?", (user_id,))
        else:
            await self.db.execute(
                "INSERT INTO selected_promos (user_id, promo_id) VALUES (?, ?)"
                " ON CONFLICT(user_id) DO UPDATE SET promo_id = excluded.promo_id", (user_id, promo_id)
            )

    # ==================================================================
    #  Настройки / логи / рассылки / платежи
    # ==================================================================
    async def get_setting(self, key: str, default: str | None = None) -> str | None:
        row = await self.db.fetchone("SELECT value FROM settings WHERE key = ?", (key,))
        if row is None:
            return DEFAULT_SETTINGS.get(key, default)
        return row["value"]

    async def set_setting(self, key: str, value: str) -> None:
        await self.db.execute(
            "INSERT INTO settings (key, value) VALUES (?, ?)"
            " ON CONFLICT(key) DO UPDATE SET value = excluded.value",
            (key, str(value)),
        )

    async def all_settings(self) -> dict[str, str]:
        rows = await self.db.fetchall("SELECT key, value FROM settings")
        values = dict(DEFAULT_SETTINGS)
        values.update({row["key"]: row["value"] for row in rows})
        return values

    async def log_admin(self, admin_id: int, action: str, details: str | None = None) -> None:
        await self.db.execute(
            "INSERT INTO admin_logs (admin_id, action, details, created_at) VALUES (?, ?, ?, ?)",
            (admin_id, action, details, now_ts()),
        )

    async def recent_logs(self, limit: int = 10) -> list[dict]:
        return await self.db.fetchall(
            "SELECT * FROM admin_logs ORDER BY id DESC LIMIT ?", (limit,)
        )

    async def create_broadcast(self, text: str, photo: str | None = None) -> int:
        broadcast_id = await self.db.fetchval(
            "INSERT INTO broadcasts (text, photo, status, created_at) VALUES (?, ?, 'running', ?) RETURNING id",
            (text, photo, now_ts()),
        )
        return int(broadcast_id)

    async def update_broadcast(self, broadcast_id: int, *, sent: int, failed: int, status: str) -> None:
        await self.db.execute(
            "UPDATE broadcasts SET sent = ?, failed = ?, status = ? WHERE id = ?",
            (sent, failed, status, broadcast_id),
        )

    async def log_payment(
        self,
        order_id: int,
        provider: str,
        external_id: str | None,
        amount_kop: int,
        status: str,
        raw: dict | None = None,
    ) -> None:
        now = now_ts()
        await self.db.execute(
            "INSERT INTO payments (order_id, provider, external_id, amount_kop, status, raw,"
            " created_at, updated_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            (
                order_id,
                provider,
                external_id,
                amount_kop,
                status,
                json.dumps(raw, ensure_ascii=False) if raw else None,
                now,
                now,
            ),
        )

    # ==================================================================
    #  Стартовые данные
    # ==================================================================
    async def seed_defaults(self) -> None:
        async with self.db.transaction():
            await self.db.executemany(
                "INSERT INTO settings (key, value) VALUES (?, ?) ON CONFLICT(key) DO NOTHING",
                list(DEFAULT_SETTINGS.items()),
            )
            products_count = int(await self.db.fetchval("SELECT COUNT(*) FROM products", (), 0))
            if products_count == 0:
                for item in DEFAULT_PRODUCTS:
                    await self.db.execute(
                        "INSERT INTO products (code, title, emoji, description, price_kop, warranty,"
                        " is_active, sort, created_at) VALUES (?, ?, ?, ?, ?, ?, 1, ?, ?)"
                        " ON CONFLICT(code) DO NOTHING",
                        (
                            item["code"],
                            item["title"],
                            item["emoji"],
                            item["description"],
                            item["price_kop"],
                            item["warranty"],
                            item["sort"],
                            now_ts(),
                        ),
                    )
