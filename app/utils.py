"""Мелкие утилиты: деньги, время, экранирование, склонения."""
from __future__ import annotations

import html
import re
from datetime import datetime, timezone


def now_ts() -> int:
    return int(datetime.now(timezone.utc).timestamp())


def h(value: object) -> str:
    """Экранирование текста для parse_mode=HTML."""
    return html.escape(str(value if value is not None else ""), quote=False)


def fmt_money(kop: int) -> str:
    """149000 -> '1 490 ₽'."""
    kop = int(kop or 0)
    sign = "-" if kop < 0 else ""
    kop = abs(kop)
    rub, cent = divmod(kop, 100)
    rub_str = f"{rub:,}".replace(",", " ")
    if cent:
        return f"{sign}{rub_str},{cent:02d} ₽"
    return f"{sign}{rub_str} ₽"


def parse_money(raw: str) -> int | None:
    """'1 490,50' -> 149050 копеек. None — если не число."""
    if raw is None:
        return None
    text = raw.strip().replace("\u00a0", "").replace(" ", "").replace("₽", "").replace("р", "")
    text = text.replace(",", ".")
    if not re.fullmatch(r"\d+(\.\d{1,2})?", text):
        return None
    rub, _, cent = text.partition(".")
    cent = (cent + "00")[:2]
    return int(rub) * 100 + int(cent)


def fmt_dt(ts: int | None, fmt: str = "%d.%m.%Y %H:%M") -> str:
    if not ts:
        return "—"
    return datetime.fromtimestamp(int(ts)).strftime(fmt)


def fmt_dt_short(ts: int | None) -> str:
    return fmt_dt(ts, "%d.%m %H:%M")


def human_delta(seconds: int) -> str:
    seconds = max(0, int(seconds))
    if seconds < 60:
        return f"{seconds} сек"
    minutes = seconds // 60
    if minutes < 60:
        return f"{minutes} мин"
    hours = minutes // 60
    return f"{hours} ч {minutes % 60} мин"


def plural(number: int, one: str, few: str, many: str) -> str:
    n = abs(int(number)) % 100
    if 11 <= n <= 19:
        return many
    n = n % 10
    if n == 1:
        return one
    if 2 <= n <= 4:
        return few
    return many


def short(text: str | None, limit: int = 60) -> str:
    text = (text or "").replace("\n", " ").strip()
    return text if len(text) <= limit else text[: limit - 1] + "…"


def mask_credentials(value: str, keep: int = 3) -> str:
    """admin@example.com:pAssw0rd -> adm***:pAs*** (для списков склада)."""
    login, sep, password = value.partition(":")
    if not sep:
        return value[:keep] + "***"
    login_part = login[:keep] + "***" if len(login) > keep else login
    pass_part = password[:keep] + "***" if len(password) > keep else "***"
    return f"{login_part}:{pass_part}"


def parse_stock_lines(raw: str) -> tuple[list[str], list[str]]:
    """Разбирает многострочный ввод склада.

    Возвращает (валидные строки, ошибки). Строка должна иметь вид login:password.
    """
    valid: list[str] = []
    errors: list[str] = []
    for line in (raw or "").splitlines():
        line = line.strip().replace("\u00a0", "")
        if not line:
            continue
        if ":" not in line:
            errors.append(line[:60])
            continue
        login, _, password = line.partition(":")
        login, password = login.strip(), password.strip()
        if not login or not password:
            errors.append(line[:60])
            continue
        valid.append(f"{login}:{password}")
    return valid, errors


def chunked(items: list, size: int):
    for i in range(0, len(items), size):
        yield items[i : i + size]
