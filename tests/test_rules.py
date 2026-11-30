import pytest

from bot.counties import ANY, parse_route
from bot.models import Point, Trip
from bot.rules import is_big, is_good, min_pay, rank_key
from bot.sentry import _is_session_lost
from bot.timefilter import TimeWindow, by_time, parse_window, split_window

P = Point(40.7, -73.9)


def trip(miles: float, pay: float, minutes: int | None = 20) -> Trip:
    drop = None if minutes is None else f"2026-11-30 08:{minutes:02d}:00"
    return Trip(1, "T-1", "2026-11-30 08:00:00", "Kings", "Queens", "", "", P, P, miles, pay, 1, "LIV", drop)


@pytest.mark.parametrize(("miles", "pay", "minutes", "good"), [
    (2, 18, 10, True),
    (2, 17.5, 10, False),
    (5, 20, 15, True),
    (5, 19, 15, False),
    (9.7, 32.34, 38, False),  # STY-9318987-A: 38 мин для 10 миль — долго
    (2, 20, 31, False),
    (5, 25, None, True),      # без DO короткий трип не отсеиваем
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


def at(hhmm: str, pay: float = 30) -> Trip:
    return Trip(1, "T", f"2026-11-30 {hhmm}:00", "K", "Q", "", "", P, P, 5, pay, 1, "")


@pytest.mark.parametrize(("text", "expected"), [
    ("8-12", ("08:00", "12:00")),
    ("07:30-10:15", ("07:30", "10:15")),
    ("22-02", ("22:00", "02:00")),
    ("8-24", ("08:00", "23:59")),
    ("25-26", None),
    ("bk", None),
])
def test_parse_window(text: str, expected: tuple[str, str] | None) -> None:
    w = parse_window(text)
    assert (w.start, w.end) == expected if w else expected is None


def test_window_contains_and_overnight() -> None:
    day = TimeWindow("08:00", "12:00")
    assert day.contains(at("08:00")) and day.contains(at("12:00")) and not day.contains(at("12:01"))
    night = TimeWindow("22:00", "02:00")
    assert night.contains(at("23:30")) and night.contains(at("01:00")) and not night.contains(at("10:00"))


def test_split_window_leaves_route() -> None:
    w, rest = split_window("bk qn 8-12")
    assert w == TimeWindow("08:00", "12:00") and rest == "bk qn"
    assert split_window(None) == (None, "")


def test_by_time_orders_by_pickup() -> None:
    assert [t.pickup_at[11:16] for t in by_time([at("10:00"), at("07:15"), at("08:30")])] == ["07:15", "08:30", "10:00"]


def test_scanner_groups_filter_by_county() -> None:
    from bot.scanner import Scanner
    from bot.models import Point as Pt
    pick, drop = Pt(40.699, -73.915), Pt(40.87, -73.83)
    def mk(i: int, pc: str, dc: str) -> Trip:
        return Trip(i, f"T{i}", f"2026-11-30 08:0{i}:00", pc, dc, "", "", pick, drop, 10, 30, 1, "")
    s = Scanner(client=None)  # type: ignore[arg-type]  # сеть не нужна
    s.upcoming = [mk(1, "Kings", "Bronx"), mk(2, "Kings", "Bronx"), mk(3, "Queens", "Bronx"), mk(4, "Queens", "Bronx")]
    kb = s.groups(2, 2, "Kings", "Bronx")
    assert [sorted(t.id for t in g.trips) for g in kb] == [[1, 2]]
    assert s.groups(2, 2, "Kings", "Queens") == []
