from datetime import datetime

from bot.finder import find_now
from bot.models import Point, Trip
from bot.planner import Stop

HOME = Point(40.65, -73.95)
NEAR_HOME = Point(40.655, -73.952)
NEAR_HOME_2 = Point(40.656, -73.951)
QUEENS = Point(40.72, -73.80)
FAR = Point(40.88, -73.85)


def trip(i: int, pu: str, do: str, pick: Point, drop: Point, pay: float) -> Trip:
    return Trip(i, f"T{i}", f"2026-11-30 {pu}:00", "Kings", "Queens", "", "", pick, drop, 8, pay, 1, "",
                f"2026-11-30 {do}:00")


def test_only_trips_starting_now_from_here() -> None:
    here = Stop(HOME, datetime(2026, 11, 30, 10, 0))
    soon = trip(1, "10:20", "10:50", NEAR_HOME, QUEENS, 30)
    later = trip(2, "13:00", "13:30", NEAR_HOME, QUEENS, 90)  # не «сейчас», хоть и дороже
    unreachable = trip(3, "10:05", "10:30", FAR, QUEENS, 60)  # из Бруклина в Бронкс за 5 мин не успеть
    found = find_now(here, None, [soon, later, unreachable], set())
    assert [t.id for leg in found for t in leg.block.trips] == [1]


def test_respects_next_booked_trip_and_reserved() -> None:
    here = Stop(HOME, datetime(2026, 11, 30, 10, 0))
    long_one = trip(1, "10:20", "11:30", NEAR_HOME, FAR, 70)
    short = trip(2, "10:25", "10:50", NEAR_HOME_2, NEAR_HOME, 25)
    booked = Stop(HOME, datetime(2026, 11, 30, 11, 15))
    assert [leg.block.trips[0].id for leg in find_now(here, booked, [long_one, short], set())] == [2]
    assert find_now(here, booked, [long_one, short], {2}) == []
