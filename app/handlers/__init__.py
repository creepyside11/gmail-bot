"""Регистрация всех обработчиков."""
from __future__ import annotations

from app.handlers.user import checkout, orders, profile, shop, start

USER_MODULES = (start, shop, checkout, orders, profile)


def setup_routers(app) -> None:
    for module in USER_MODULES:
        app.router.include(module.router)
    from app.handlers.admin import register_admin_handlers

    register_admin_handlers(app)
