"""Регистрация админ-обработчиков (все с фильтром «только админ»)."""
from __future__ import annotations

from app.handlers.admin import (
    broadcast,
    orders,
    panel,
    payments,
    products,
    promos,
    settings,
    stock,
    users,
)
from app.handlers.admin.common import ADMIN_ONLY

MODULES = (panel, products, stock, orders, users, promos, broadcast, settings, payments)


def register_admin_handlers(app) -> None:
    for module in MODULES:
        app.router.include(module.router, ADMIN_ONLY)
