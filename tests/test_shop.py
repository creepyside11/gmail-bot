"""Тесты репозитория: склад, бронирование, промокоды, заказы."""
from __future__ import annotations

import pytest

from app.utils import now_ts, parse_stock_lines


async def test_seed_defaults(app):
    products = await app.repo.list_products()
    assert len(products) == 3
    assert (await app.repo.get_setting("shop_name")) == "Baltika Market"
    settings = await app.repo.all_settings()
    assert settings["payments_sbp"] == "1"
    assert settings["referral_percent"] == "10"


async def test_add_stock_and_counts(app):
    added, duplicates = await app.repo.add_stock(
        1, ["user1@gmail.com:pass1", "user2@gmail.com:pass2", "user1@gmail.com:pass1"]
    )
    assert added == 2
    assert duplicates == ["user1@gmail.com:pass1"]
    assert await app.repo.available_count(1) == 2
    breakdown = await app.repo.stock_breakdown(1)
    assert breakdown["available"] == 2


async def test_reserve_release_and_oversell(app):
    await app.repo.add_stock(1, ["a@gmail.com:1", "b@gmail.com:2", "c@gmail.com:3"])
    order = await app.repo.create_order(100, product_id=1, qty=2, total_kop=9800)

    reserved = await app.repo.reserve_stock(1, 2, order["id"], 600)
    assert len(reserved) == 2
    assert await app.repo.available_count(1) == 1
    assert (await app.repo.stock_breakdown(1))["reserved"] == 2

    # не хватает товара — бронь не создаётся
    assert await app.repo.reserve_stock(1, 5, order["id"], 600) == []

    await app.repo.release_order_stock(order["id"])
    assert await app.repo.available_count(1) == 3


async def test_promo_validation_and_usage(app):
    promo_id = await app.repo.create_promo("SALE10", "percent", 10, per_user_limit=1)
    promo, error = await app.repo.validate_promo("sale10", 100, 10000)
    assert error is None and promo["id"] == promo_id
    assert app.repo.promo_discount(promo, 10000) == 1000

    await app.repo.use_promo(promo_id, 100, 1)
    promo, error = await app.repo.validate_promo("SALE10", 100, 10000)
    assert promo is None and "уже использовали" in error

    # другой пользователь может применить
    promo, error = await app.repo.validate_promo("SALE10", 200, 10000)
    assert error is None

    # минимальная сумма
    promo_id2 = await app.repo.create_promo("MIN500", "fixed", 50000, min_total_kop=50000)
    promo, error = await app.repo.validate_promo("MIN500", 100, 10000)
    assert promo is None and error


async def test_order_expiry_releases_stock(app):
    await app.repo.add_stock(1, ["x@gmail.com:1"])
    order = await app.repo.create_order(100, product_id=1, qty=1, total_kop=4900, expires_at=now_ts() - 10)
    await app.repo.reserve_stock(1, 1, order["id"], 60)

    expired = await app.repo.expire_pending_orders()
    assert len(expired) == 1
    fresh = await app.repo.get_order(order["id"])
    assert fresh["status"] == "expired"
    assert await app.repo.available_count(1) == 1


async def test_mark_paid_is_idempotent(app):
    order = await app.repo.create_order(100, product_id=1, qty=1, total_kop=4900)
    assert await app.repo.mark_paid(order["id"]) is True
    assert await app.repo.mark_paid(order["id"]) is False
    stats = await app.repo.orders_stats()
    assert int(stats["revenue"]) == 4900
    assert int(stats["paid"]) == 1


async def test_parse_stock_lines():
    valid, errors = parse_stock_lines("a@b.c:pass\nмусор\nx:y\n:\nq:")
    assert valid == ["a@b.c:pass", "x:y"]
    assert errors == ["мусор", ":", "q:"]


async def test_search_and_stats(app):
    await app.repo.ensure_user(555, "vasya", "Вася")
    found = await app.repo.search_users("vasya")
    assert len(found) == 1 and found[0]["tg_id"] == 555
    assert await app.repo.count_users() >= 1


async def test_settings_update(app):
    await app.repo.set_setting("shop_name", "Мой магазин")
    await app.settings.load()
    assert app.settings.get("shop_name") == "Мой магазин"
    await app.settings.set("min_topup_kop", "50000")
    assert app.settings.get_int("min_topup_kop") == 50000
