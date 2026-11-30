"""Правила «хорошего» трипа по опыту диспетчеров.

- до 3 миль — от $18;
- 3–10 миль — от $20;
- 10–20 миль — от $25 и по времени PU→DO не больше 30 минут;
- 20+ миль — от $45.
"""

from bot.models import Trip

BIG_PAY = 50.0
MAX_MINUTES_FOR_LONG = 30


def min_pay(mileage: float) -> float:
    """Минимальная оплата, при которой трип такой длины стоит брать."""
    if mileage < 3:
        return 18
    if mileage < 10:
        return 20
    if mileage < 20:
        return 25
    return 45


def is_good(t: Trip) -> bool:
    if t.pay < min_pay(t.mileage):
        return False
    if 10 <= t.mileage < 20:
        minutes = t.duration_minutes
        return minutes is not None and minutes <= MAX_MINUTES_FOR_LONG
    return True


def is_big(t: Trip) -> bool:
    return t.pay >= BIG_PAY


def rank_key(t: Trip) -> float:
    """Чем больше, тем лучше: доллары в час по PU→DO, без времени — $/миля как запасной вариант."""
    per_hour = t.pay_per_hour
    return per_hour if per_hour is not None else t.pay_per_mile * 20
