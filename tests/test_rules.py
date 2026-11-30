import pytest

from bot.counties import ANY, parse_route
from bot.models import Point, Trip
from bot.rules import is_big, is_good, min_pay, rank_key
from bot.sentry import _is_session_lost

P = Point(40.7, -73.9)


def trip(miles: float, pay: float, minutes: int | None = 20) -> Trip:
    drop = None if minutes is None else f"2026-11-30 08:{minutes:02d}:00"
    return Trip(1, "T-1", "2026-11-30 08:00:00", "Kings", "Queens", "", "", P, P, miles, pay, 1, "LIV", drop)


@pytest.mark.parametrize(("miles", "pay", "minutes", "good"), [
    (2, 18, 10, True),
    (2, 17.5, 10, False),
    (5, 20, 15, True),
    (5, 19, 15, False),
    (12, 28, 25, True),
    (12, 28, 45, False),     # 10+ миль дольше 30 минут — плохо
    (12, 24, 20, False),
    (12, 30, None, False),   # без DO время не проверить
    (22, 45, 50, True),
    (22, 40, 50, False),
])
def test_is_good(miles: float, pay: float, minutes: int | None, good: bool) -> None:
    assert is_good(trip(miles, pay, minutes)) is good


def test_min_pay_thresholds() -> None:
    assert [min_pay(m) for m in (1, 3, 9.9, 10, 19.9, 20)] == [18, 20, 20, 25, 25, 45]


def test_big_and_rank_by_hour() -> None:
    assert is_big(trip(15, 50)) and not is_big(trip(15, 49.99))
    fast = trip(5, 20, 10)   # $120/ч
    slow = trip(5, 30, 40)   # $45/ч
    assert rank_key(fast) > rank_key(slow)


def test_duration_from_pu_do() -> None:
    assert trip(5, 20, 25).duration_minutes == 25
    assert trip(5, 20, None).duration_minutes is None


@pytest.mark.parametrize(("args", "expected"), [
    (None, (ANY, ANY)),
    ("bk qn", ("Kings", "Queens")),
    ("Kings > Queens", ("Kings", "Queens")),
    ("New York - Bronx", ("New York", "Bronx")),
    ("* bx", (ANY, "Bronx")),
    ("qn", ("Queens", ANY)),
    ("paris london", None),
])
def test_parse_route(args: str | None, expected: tuple[str, str] | None) -> None:
    assert parse_route(args) == expected


def test_session_lost_detection() -> None:
    assert _is_session_lost(401, "")
    assert _is_session_lost(500, '{"message":"Session Expired"}')
    assert _is_session_lost(200, "<html>login</html>")
    assert not _is_session_lost(200, '[{"id":1,"note":"expired"}]')
    assert not _is_session_lost(500, '{"message":"db error"}')
