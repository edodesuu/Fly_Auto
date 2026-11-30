"""Правила «хорошего» трипа по опыту диспетчеров.

- до 3 миль — от $18;
- 3–10 миль — от $20;
- 10–20 миль — от $25;
- 20+ миль — от $45.
Трипы до 20 миль — не дольше 30 минут PU→DO (для 10+ миль время обязано быть известно).
"""

from bot.models import Trip

BIG_PAY = 50.0
MAX_MINUTES = 30
NO_TIME_LIMIT_FROM_MILES = 20
TIME_REQUIRED_FROM_MILES = 10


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
    if t.mileage >= NO_TIME_LIMIT_FROM_MILES:
        return True
    minutes = t.duration_minutes
    if minutes is None:
        return t.mileage < TIME_REQUIRED_FROM_MILES
    return minutes <= MAX_MINUTES


def is_big(t: Trip) -> bool:
    return t.pay >= BIG_PAY


def rank_key(t: Trip) -> float:
    """Чем больше, тем лучше: доллары в час по PU→DO, без времени — $/миля как запасной вариант."""
    per_hour = t.pay_per_hour
    return per_hour if per_hour is not None else t.pay_per_mile * 20
