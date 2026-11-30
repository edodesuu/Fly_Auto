"""Правила «хорошего» трипа и группы — по доллару в час фактической занятости.

Время берётся из модели архива (bot.travel), а не из плана брокера: трип $25 / 7 миль
на деле занимает ~35–40 минут и для дабла невыгоден.

- одиночный трип: от $50 в час и не дешевле минимума по милям (короткие дешёвые
  трипы съедает порожняк до них);
- дабл/трипл/мульти: от $70 в час на весь блок.
Цель на смену 10–12 часов — $400+, в идеале $500–600.
"""

from bot.models import Trip, TripGroup
from bot.travel import block_minutes, busy_minutes

BIG_PAY = 50.0
SOLO_MIN_PER_HOUR = 50.0
GROUP_MIN_PER_HOUR = 70.0
DAY_TARGET = 400.0


def min_pay(mileage: float) -> float:
    """Минимальная оплата, при которой трип такой длины стоит брать."""
    if mileage < 3:
        return 18
    if mileage < 10:
        return 20
    if mileage < 20:
        return 25
    return 45


def per_hour(t: Trip) -> float:
    """Доллары в час занятости одиночным трипом."""
    return t.pay / busy_minutes(t) * 60


def group_per_hour(g: TripGroup) -> float:
    """Доллары в час занятости всем блоком группы."""
    return g.total_pay / block_minutes(g.trips) * 60


def is_good(t: Trip) -> bool:
    return t.pay >= min_pay(t.mileage) and per_hour(t) >= SOLO_MIN_PER_HOUR


def is_good_group(g: TripGroup) -> bool:
    return group_per_hour(g) >= GROUP_MIN_PER_HOUR


def is_big(t: Trip) -> bool:
    return t.pay >= BIG_PAY


def rank_key(t: Trip) -> float:
    """Чем больше, тем лучше: доллары в час занятости."""
    return per_hour(t)
