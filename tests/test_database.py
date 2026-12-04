"""Регрессии для параллельных операций и переноса SQLite."""
import asyncio

import pytest

from app.db.database import Database
from app.db.repo import Repo
from tools.migrate_sqlite_to_postgres import MigrationError, migrate


async def test_concurrent_stock_reservations_and_balance_debits(app):
    repo = app.repo
    user_id = 4_000_000_001
    await repo.ensure_user(user_id, "buyer", "Покупатель")
    await repo.adjust_balance(user_id, 10000)
    await repo.add_stock(1, ["one@example.invalid:dummy", "two@example.invalid:dummy"])
    first, second = await asyncio.gather(
        repo.create_order(user_id, product_id=1), repo.create_order(user_id, product_id=1)
    )
    reservations = await asyncio.gather(
        repo.reserve_stock(1, 2, first["id"], 300),
        repo.reserve_stock(1, 2, second["id"], 300),
    )
    assert sorted(map(len, reservations)) == [0, 2]
    assert await repo.available_count(1) == 0

    debits = await asyncio.gather(repo.debit_balance(user_id, 7000), repo.debit_balance(user_id, 7000))
    assert sorted(debits) == [False, True]
    assert (await repo.get_user(user_id))["balance_kop"] == 3000


async def test_sqlite_migration_preserves_data_and_id_sequence(tmp_path, postgres_test_url):
    if not postgres_test_url:
        pytest.skip("Требуется TEST_POSTGRES_URL")
    source = tmp_path / "legacy.sqlite"
    sqlite = Database(source)
    await sqlite.connect()
    repo = Repo(sqlite)
    try:
        user_id = 4_000_000_001
        await repo.seed_defaults()
        await repo.ensure_user(user_id, "buyer", "Покупатель")
        await repo.adjust_balance(user_id, 9900)
        await repo.add_stock(1, ["sample@example.invalid:dummy"])
        order = await repo.create_order(user_id, product_id=1, total_kop=4900)
        await repo.reserve_stock(1, 1, order["id"], 300)
        await repo.set_order_payment(
            order["id"], method="crypto", provider="crypto", external_id="invoice-1", pay_url=None
        )
        deleted = await repo.create_order(user_id, product_id=1)
        await sqlite.execute("DELETE FROM orders WHERE id = ?", (deleted["id"],))
        await repo.set_setting("shop_name", "Перенесённый магазин")
    finally:
        await sqlite.close()

    counts = await migrate(source, postgres_test_url)
    assert counts["orders"] == counts["stock_items"] == 1
    with pytest.raises(MigrationError, match="уже содержит данные"):
        await migrate(source, postgres_test_url)

    postgres = Database(source, database_url=postgres_test_url)
    await postgres.connect()
    try:
        repo = Repo(postgres)
        assert (await repo.get_user(user_id))["balance_kop"] == 9900
        assert (await repo.get_order_by_external("invoice-1"))["id"] == order["id"]
        assert (await repo.stock_breakdown(1))["reserved"] == 1
        assert await repo.get_setting("shop_name") == "Перенесённый магазин"
        assert (await repo.create_order(user_id))["id"] > deleted["id"]
    finally:
        await postgres.close()
