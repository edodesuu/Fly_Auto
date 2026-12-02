from datetime import datetime

from bot.finder import find_in_gaps
from bot.models import Point, Trip
from bot.planner import Stop
from bot.timefilter import TimeWindow

HOME = Point(40.65, -73.95)
NEAR_HOME = Point(40.655, -73.952)
QUEENS = Point(40.72, -73.80)
NEAR_QUEENS = Point(40.722, -73.802)
DAY = TimeWindow("06:00", "23:00")


def trip(i: int, pu: str, do: str, pick: Point, drop: Point, pay: float) -> Trip:
    return Trip(i, f"T{i}", f"2026-11-30 {pu}:00", "Kings", "Queens", "", "", pick, drop, 8, pay, 1, "",
                f"2026-11-30 {do}:00")


def test_fills_gap_before_booked_trip_and_after_last_do() -> None:
    now = datetime(2026, 11, 30, 8, 0)
    booked = trip(1, "11:00", "11:40", NEAR_HOME, QUEENS, 30)
    fits = trip(11, "08:30", "09:00", NEAR_HOME, QUEENS, 30)  # успевает вернуться к 11:00
    clash = trip(12, "10:30", "11:10", NEAR_HOME, QUEENS, 60)  # к 11:00 не вернуться
    after = trip(13, "12:00", "12:30", NEAR_QUEENS, HOME, 30)  # от DO назначенного в Квинсе
    gaps = find_in_gaps(Stop(HOME, now), None, [booked], [fits, clash, after], DAY, set(), now)
    assert len(gaps) == 2
    assert gaps[0].after is None and gaps[0].until is booked
    assert [t.id for leg in gaps[0].plan.legs for t in leg.block.trips] == [11]
    assert gaps[1].after is booked and gaps[1].until is None
    assert [t.id for leg in gaps[1].plan.legs for t in leg.block.trips][0] == 13


def test_skips_short_gap() -> None:
    now = datetime(2026, 11, 30, 8, 0)
    booked = trip(1, "08:10", "08:40", NEAR_HOME, QUEENS, 30)
    gaps = find_in_gaps(Stop(HOME, now), None, [booked], [], DAY, set(), now)
    assert [g.after for g in gaps] == [booked]
