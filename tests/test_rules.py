from collections.abc import Iterator

import pytest

from bot import travel

from bot.counties import ANY, parse_route
from bot.models import Point, Trip, TripGroup
from bot.rules import group_per_hour, is_big, is_good, is_good_group, min_pay, per_hour, rank_key
from bot.sentry import _is_session_lost
from bot.timefilter import TimeWindow, by_time, parse_window, split_window

P = Point(40.7, -73.9)


# Линейная модель для проверки правил: 4 мин на милю в любой час, ожидание на pickup 4 мин.
# Занятость одиночным трипом = 4 + 4 * мили + 2 (высадка).
LINEAR = {
    "road_centers": [1, 5, 10, 20], "straight_centers": [1, 5, 10, 20],
    "road": {str(h): [4, 20, 40, 80] for h in range(24)},
    "straight": {str(h): [4, 20, 40, 80] for h in range(24)},
    "county_factor": {"Kings|Kings": 1.5}, "pickup_wait_minutes": 4,
}


@pytest.fixture(autouse=True)
def linear_model() -> Iterator[None]:
    travel.set_model(LINEAR)
    yield
    travel.set_model(None)


def trip(miles: float, pay: float, county: str = "Queens", at: str = "08:00", pick: Point = P) -> Trip:
    return Trip(1, "T-1", f"2026-11-30 {at}:00", county, county, "", "", pick, P, miles, pay, 1, "LIV")


@pytest.mark.parametrize(("miles", "pay", "good"), [
    (7, 25, False),   # 34 мин → $44/ч: «хороший» по старому /top, но невыгодный
    (7, 30, True),    # $53/ч
    (3, 20, True),    # 18 мин → $67/ч
    (2, 17, False),   # $70/ч, но дешевле минимума $18 — съест порожняк
    (22, 45, False),  # 94 мин → $29/ч
    (22, 80, True),   # $51/ч
])
def test_is_good_by_real_hourly(miles: float, pay: float, good: bool) -> None:
    assert is_good(trip(miles, pay)) is good


def test_county_factor_slows_brooklyn() -> None:
    assert travel.ride_minutes(trip(5, 20, "Kings")) == 30
    assert per_hour(trip(5, 30, "Kings")) < per_hour(trip(5, 30, "Queens"))


def test_interpolation_and_extrapolation() -> None:
    assert travel.ride_minutes_by_road(7.5, 9) == 30
    assert travel.ride_minutes_by_road(40, 9) == 160
    assert travel.ride_minutes_by_road(0.5, 9) == 2


def test_min_pay_thresholds() -> None:
    assert [min_pay(m) for m in (1, 3, 9.9, 10, 19.9, 20)] == [18, 20, 20, 25, 25, 45]


def test_big_and_rank_by_hour() -> None:
    assert is_big(trip(15, 50)) and not is_big(trip(15, 49.99))
    assert rank_key(trip(3, 20)) > rank_key(trip(7, 25))


def test_double_hourly_counts_whole_block() -> None:
    mile = 1 / 52.4  # градус долготы на этой широте ≈ 52.4 мили
    near, drop = Point(40.7, -73.9 + mile), Point(40.7, -73.9 + 5 * mile)

    def leg(i: int, at: str, pick: Point, pay: float) -> Trip:
        return Trip(i, f"T-{i}", f"2026-11-30 {at}:00", "Queens", "Queens", "", "", pick, drop, 5, pay, 1, "LIV")

    pair = (leg(1, "08:00", P, 40), leg(2, "08:10", near, 40))
    # ожидание 4; ко второму pickup успеваем к 8:10, ещё 4 ожидания = 14;
    # 4 мили до общего DO = 16 и две высадки по 2 → 34 минуты на весь блок.
    assert abs(travel.block_minutes(pair) - 34) < 0.5
    g = TripGroup(pair, 1, 10, 0)
    assert round(group_per_hour(g)) == 141 and is_good_group(g)
    cheap = TripGroup((leg(1, "08:00", P, 15), leg(2, "08:10", near, 20)), 1, 10, 0)
    assert not is_good_group(cheap)  # $35 за 34 минуты ≈ $62/ч — меньше $70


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
